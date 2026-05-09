package main

import (
	"bufio"
	"context"
	"flag"
	"fmt"
	"html"
	"net"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/pkg/browser"
)

// browserOpen is the function used to open the OIDC authorization URL.
// Overridable in tests to simulate browser interaction without a real browser.
var browserOpen = browser.OpenURL

// LoginConfig holds the parameters for the login flow.
type LoginConfig struct {
	IssuerURL  string
	ClientID   string
	GatewayURL string
	Port       int
}

// callbackResult carries the result from the local callback server back to runLogin.
type callbackResult struct {
	token *TokenResponse
	err   error
}

// fetchTokens executes the OIDC PKCE flow and saves tokens to the token store.
// It does NOT touch ~/.claude/settings.json.
func fetchTokens(cfg *LoginConfig) (*TokenResponse, error) {
	// 1. OIDC discovery.
	discovery, err := discoverOIDC(cfg.IssuerURL)
	if err != nil {
		return nil, err
	}

	// 2. PKCE setup.
	codeVerifier, err := generateCodeVerifier()
	if err != nil {
		return nil, fmt.Errorf("could not generate PKCE verifier: %w", err)
	}
	codeChallenge := computeCodeChallenge(codeVerifier)
	state, err := generateState()
	if err != nil {
		return nil, fmt.Errorf("could not generate state: %w", err)
	}

	// 3. Build authorization URL and open browser.
	redirectURI := fmt.Sprintf("http://localhost:%d/callback", cfg.Port)
	authURL := buildAuthURL(discovery.AuthorizationEndpoint, cfg.ClientID, redirectURI, codeChallenge, state)

	fmt.Fprintf(os.Stderr, "Opening browser for login...\nIf nothing opens, visit:\n%s\n\n", authURL)
	if err := browserOpen(authURL); err != nil {
		// Non-fatal: user can open manually.
		fmt.Fprintf(os.Stderr, "Could not open browser automatically: %v\n", err)
	}

	// 4. Wait for callback (5-minute timeout).
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()

	tr, err := startCallbackServer(ctx, cfg.Port, state, codeVerifier, discovery.TokenEndpoint, cfg.ClientID)
	if err != nil {
		return nil, fmt.Errorf("login failed: %w", err)
	}

	// 5. Store tokens.
	ts := &TokenStore{
		AccessToken:   tr.AccessToken,
		IDToken:       tr.IDToken,
		RefreshToken:  tr.RefreshToken,
		ExpiresAt:     time.Now().UTC().Add(time.Duration(tr.ExpiresIn) * time.Second),
		TokenEndpoint: discovery.TokenEndpoint,
	}
	if err := SaveTokenStore(ts); err != nil {
		return nil, fmt.Errorf("could not save tokens: %w", err)
	}

	return tr, nil
}

// runLogin executes the full OIDC PKCE login flow and updates ~/.claude/settings.json.
// Called only by the `login` command — not the helper.
func runLogin(cfg *LoginConfig) error {
	tr, err := fetchTokens(cfg)
	if err != nil {
		return err
	}

	// Update ~/.claude/settings.json.
	helperPath, err := os.Executable()
	if err != nil {
		return fmt.Errorf("could not determine binary path: %w", err)
	}
	settings, err := LoadClaudeSettings()
	if err != nil {
		return fmt.Errorf("could not read Claude settings: %w", err)
	}
	ttlMS := int64(tr.ExpiresIn) * 1000
	settings = MergeGatewayConfig(settings, helperPath, cfg.GatewayURL, ttlMS, cfg.IssuerURL, cfg.ClientID, cfg.Port)
	if err := SaveClaudeSettings(settings); err != nil {
		return fmt.Errorf("could not update Claude settings: %w", err)
	}

	fmt.Fprintf(os.Stderr, "Login successful. Claude Code is now configured to use %s.\n", cfg.GatewayURL)
	return nil
}

// startCallbackServer starts a local HTTP server that waits for the OIDC redirect.
// Blocks until a callback is received or ctx is cancelled.
func startCallbackServer(ctx context.Context, port int, expectedState, codeVerifier, tokenEndpoint, clientID string) (*TokenResponse, error) {
	resultCh := make(chan callbackResult, 1)
	redirectURI := fmt.Sprintf("http://localhost:%d/callback", port)

	mux := http.NewServeMux()
	srv := &http.Server{Addr: fmt.Sprintf(":%d", port), Handler: mux}

	mux.HandleFunc("/callback", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		w.Header().Set("Content-Type", "text/html; charset=utf-8")

		// Provider returned an error.
		if errParam := q.Get("error"); errParam != "" {
			desc := q.Get("error_description")
			if desc == "" {
				desc = errParam
			}
			fmt.Fprint(w, errorPage(desc))
			resultCh <- callbackResult{err: fmt.Errorf("%s", desc)}
			return
		}

		// State mismatch (CSRF check).
		if q.Get("state") != expectedState {
			fmt.Fprint(w, errorPage("state mismatch — possible CSRF attack"))
			resultCh <- callbackResult{err: fmt.Errorf("state mismatch")}
			return
		}

		// Exchange the authorization code for tokens.
		tr, err := exchangeCode(tokenEndpoint, clientID, q.Get("code"), redirectURI, codeVerifier)
		if err != nil {
			fmt.Fprint(w, errorPage(err.Error()))
			resultCh <- callbackResult{err: err}
			return
		}

		fmt.Fprint(w, successPage())
		resultCh <- callbackResult{token: tr}
	})

	ln, err := net.Listen("tcp", fmt.Sprintf(":%d", port))
	if err != nil {
		return nil, fmt.Errorf("cannot start callback server on port %d: %w", port, err)
	}
	go srv.Serve(ln)
	defer srv.Shutdown(context.Background())

	select {
	case res := <-resultCh:
		return res.token, res.err
	case <-ctx.Done():
		return nil, fmt.Errorf("login timed out after 5 minutes")
	}
}

// collectConfig gathers login configuration from flags, existing settings, or interactive prompts.
func collectConfig(args []string) (*LoginConfig, error) {
	fs := flag.NewFlagSet("login", flag.ContinueOnError)
	var issuer, clientID, gatewayURL string
	var port int
	fs.StringVar(&issuer, "issuer", "", "OIDC issuer URL")
	fs.StringVar(&clientID, "client-id", "crd-llm-gateway", "OIDC client ID")
	fs.StringVar(&gatewayURL, "gateway-url", "", "LiteLLM gateway URL")
	fs.IntVar(&port, "port", 9876, "Local redirect port")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}

	// Fill from existing settings.json env block.
	settings, _ := LoadClaudeSettings()
	if env, ok := settings["env"].(map[string]interface{}); ok {
		if issuer == "" {
			issuer, _ = env["GATEWAY_ISSUER_URL"].(string)
		}
		if clientID == "" {
			clientID, _ = env["GATEWAY_CLIENT_ID"].(string)
		}
		if gatewayURL == "" {
			gatewayURL, _ = env["ANTHROPIC_BASE_URL"].(string)
		}
		if port == 9876 {
			if portStr, ok := env["GATEWAY_REDIRECT_PORT"].(string); ok {
				fmt.Sscanf(portStr, "%d", &port)
			}
		}
	}

	// Prompt for anything still missing.
	reader := bufio.NewReader(os.Stdin)
	if issuer == "" {
		fmt.Print("OIDC Issuer URL: ")
		issuer, _ = reader.ReadString('\n')
		issuer = strings.TrimSpace(issuer)
	}
	if clientID == "" {
		fmt.Print("Client ID: ")
		clientID, _ = reader.ReadString('\n')
		clientID = strings.TrimSpace(clientID)
	}
	if gatewayURL == "" {
		fmt.Print("LiteLLM Gateway URL: ")
		gatewayURL, _ = reader.ReadString('\n')
		gatewayURL = strings.TrimSpace(gatewayURL)
	}

	issuer = strings.TrimRight(issuer, "/")
	gatewayURL = strings.TrimRight(gatewayURL, "/")

	if issuer == "" || clientID == "" || gatewayURL == "" {
		return nil, fmt.Errorf("--issuer, --client-id, and --gateway-url are required")
	}

	return &LoginConfig{
		IssuerURL:  issuer,
		ClientID:   clientID,
		GatewayURL: gatewayURL,
		Port:       port,
	}, nil
}

func successPage() string {
	return `<!DOCTYPE html><html>
<head><title>Login Successful</title></head>
<body style="font-family:sans-serif;text-align:center;padding:50px">
<h1 style="color:#2e7d32">&#x2713; Login successful!</h1>
<p>You can close this tab.</p>
<p>Claude Code is now connected to the LiteLLM gateway.</p>
</body></html>`
}

func errorPage(reason string) string {
	return fmt.Sprintf(`<!DOCTYPE html><html>
<head><title>Login Failed</title></head>
<body style="font-family:sans-serif;text-align:center;padding:50px">
<h1 style="color:#c62828">&#x2717; Login failed</h1>
<p><code>%s</code></p>
<p>Please close this tab and run <code>gateway-auth login</code> to try again.</p>
</body></html>`, html.EscapeString(reason))
}
