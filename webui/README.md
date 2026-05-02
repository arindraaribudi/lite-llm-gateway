# LiteLLM Gateway Web UI

A simple chat interface for testing the LiteLLM Gateway with OIDC authentication.

## Features

- **OIDC Token Input**: Paste your JWT token to authenticate
- **Token Parsing**: Automatically extracts user ID from JWT claims
- **Model Selection**: Choose between available models (GPT-4o, Claude, Llama3, etc.)
- **Real-time Chat**: Send messages and receive responses from the gateway
- **Local Storage**: Token is saved in browser localStorage for convenience
- **Error Handling**: Clear error messages for auth and API failures

## Usage

### Getting a Test Token

To test the UI, you need a valid JWT token signed by your OIDC provider. The token must include:
- `sub` (subject/user ID) claim
- `aud` (audience) matching your gateway's `OIDC_AUDIENCE`
- `exp` (expiration) in the future
- Valid signature from your provider's JWKS

### Testing with Docker Compose

1. Start the stack:
   ```bash
   docker-compose up
   ```

2. Open http://localhost:3000 in your browser

3. Paste your JWT token in the token input field and click "Set Token"

4. Select a model from the dropdown

5. Type a message and click Send

### Token Format

Tokens should be in JWT format (3 base64-encoded parts separated by dots):
```
eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyLTEyMyIsImF1ZCI6InRlc3QtZ2F0ZXdheSIsImV4cCI6MTcxODEyMzQ1Nn0.signature...
```

### Troubleshooting

- **"Token set but auth failed"**: Check that the token's `aud` claim matches your gateway's `OIDC_AUDIENCE` env var
- **"Rate limit exceeded"**: You've hit the per-user rate limit (default 60 RPM). Wait or use a different user token
- **"Model not found"**: The selected model isn't configured in `config.yaml`
- **CORS errors**: Ensure the gateway is running and accessible at `http://gateway:8000`

## Architecture

The UI communicates directly with the gateway's `/v1/chat/completions` endpoint, sending the JWT in the `Authorization: Bearer <token>` header. The gateway's OIDC middleware validates the token and injects the user ID for rate limiting and observability.
