# Ollama Integration Guide

This guide explains how to set up Ollama with the Lite LLM Gateway to use cloud-based models that require authentication.

## Supported Models

The gateway now supports three cloud-based Ollama models:

1. **Kimi** (`kimi-k2.6:cloud`) - Fast reasoning model
2. **MiniMax** (`minimax-m2.7:cloud`) - Efficient multimodal model
3. **GLM** (`glm-4.7:cloud`) - General-purpose language model

## Prerequisites

- Docker and Docker Compose
- Ollama account with API access
- Authentication token from Ollama

## Step 1: Get Your Ollama Authentication Token

### Option A: Using Ollama CLI (Recommended)

```bash
# First, install Ollama if you haven't already
# https://ollama.ai

# Login to your Ollama account
ollama login

# This will prompt you to enter your username and password
# The auth token will be stored in ~/.ollama/auth.json
```

### Option B: Manual Token Setup

If you already have an authentication token:

1. Get your token from [Ollama API](https://ollama.ai/account/api)
2. Create the auth file (see Step 2 below)

## Step 2: Configure Authentication

### Create Auth Directory

```bash
mkdir -p ./ollama_auth
```

### Copy Auth Token to Docker

After logging in with `ollama login`, your token is stored in `~/.ollama/auth.json`.

**Copy it to the gateway directory:**

```bash
# On macOS/Linux
cp ~/.ollama/auth.json ./ollama_auth/

# Or manually create it with your token
cat > ./ollama_auth/config.json << 'EOF'
{
  "apis": {
    "ollama.ai": {
      "token": "your-token-here"
    }
  }
}
EOF
```

## Step 3: Start the Services with Ollama

```bash
# Start with Ollama enabled
docker-compose --profile with-ollama up -d

# Or start without Ollama (default)
docker-compose up -d
```

## Step 4: Verify Ollama is Running

```bash
# Check container status
docker-compose ps

# Test Ollama endpoint
curl http://localhost:11434/api/tags

# Check gateway can reach Ollama
docker-compose exec gateway curl http://ollama:11434/api/tags
```

## Step 5: Pull Models into Ollama

Once Ollama container is running with authentication, pull the models:

```bash
# Pull the three cloud models
docker-compose exec ollama ollama pull kimi-k2.6:cloud
docker-compose exec ollama ollama pull minimax-m2.7:cloud
docker-compose exec ollama ollama pull glm-4.7:cloud

# Or pull individual models
docker-compose exec ollama ollama pull kimi-k2.6:cloud
```

**Note:** The first pull will take some time as it downloads the models.

## Step 6: Test with Web UI

1. Open http://localhost:3000
2. Paste a valid JWT token
3. Select one of the Ollama models (kimi, minimax, or glm)
4. Send a message

## Configuration Reference

### docker-compose.yml

The Ollama service is configured with:

- **Port:** 11434 (standard Ollama port)
- **Volume:** `ollama_data` for model storage
- **Auth:** `./ollama_auth` directory mounted read-only
- **Memory:** 4GB (adjustable based on your system)
- **Profile:** `with-ollama` (optional - use `--profile with-ollama` to enable)

### config.yaml

Three models are now configured:

```yaml
- model_name: kimi
  litellm_params:
    model: ollama/kimi-k2.6:cloud
    api_base: http://ollama:11434

- model_name: minimax
  litellm_params:
    model: ollama/minimax-m2.7:cloud
    api_base: http://ollama:11434

- model_name: glm
  litellm_params:
    model: ollama/glm-4.7:cloud
    api_base: http://ollama:11434
```

## Troubleshooting

### "Connection refused" error

```bash
# Check if Ollama container is running
docker-compose ps ollama

# View Ollama logs
docker-compose logs ollama

# Restart Ollama
docker-compose restart ollama
```

### Authentication failures

```bash
# Check auth file exists and is readable
ls -la ./ollama_auth/

# View Ollama auth logs
docker-compose logs ollama | grep -i auth

# Re-login and copy token
ollama login
cp ~/.ollama/auth.json ./ollama_auth/
```

### Model not found

```bash
# List available models in Ollama
docker-compose exec ollama ollama list

# Pull a model manually
docker-compose exec ollama ollama pull kimi-k2.6:cloud

# Check model status
docker-compose exec ollama ollama show kimi-k2.6:cloud
```

### Rate limiting issues

If you hit rate limits with Ollama API:

1. Check your Ollama API quota
2. Verify your authentication token is valid
3. Wait before retrying requests

## Performance Tuning

### Memory Configuration

For different hardware, adjust `mem_limit` in docker-compose.yml:

```yaml
ollama:
  mem_limit: 2g  # For 4GB RAM system
  # or
  mem_limit: 8g  # For 16GB+ RAM system
```

### Model Parameters

Control inference parameters via gateway environment:

```bash
# In .env
OLLAMA_NUM_THREAD=4  # CPU threads
OLLAMA_NUM_GPU=1     # GPU count
```

## Advanced: Custom Model Selection

To use different Ollama models, edit `config.yaml`:

```yaml
- model_name: custom-model
  litellm_params:
    model: ollama/your-model-name
    api_base: http://ollama:11434
```

Then restart the gateway:

```bash
docker-compose restart gateway
```

## Support for Additional Providers

The gateway also supports:

- **OpenAI** (GPT-4o, GPT-4 Turbo)
- **Anthropic** (Claude 3.5 Sonnet)
- **Local Ollama** (Any Ollama-compatible model)

Configure additional providers in `config.yaml` and add credentials to `.env`.

## Security Notes

⚠️ **Important:**

1. Never commit `./ollama_auth/` to version control
2. Keep your Ollama token private - store it only in `./ollama_auth/`
3. Use `.env` for sensitive environment variables
4. Regenerate tokens if they're accidentally exposed

```bash
# Add to .gitignore
echo "ollama_auth/" >> .gitignore
echo ".env" >> .gitignore
```

## Next Steps

1. Set up Ollama authentication as described above
2. Start services with `docker-compose --profile with-ollama up`
3. Test models through the web UI
4. Monitor logs for any issues
5. Adjust resource limits based on performance

For more information, visit:
- [Ollama Documentation](https://ollama.ai)
- [LiteLLM Documentation](https://docs.litellm.ai)
