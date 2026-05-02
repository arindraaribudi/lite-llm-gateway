# Ollama Integration Guide

This guide explains how to set up Ollama with the Lite LLM Gateway to use cloud-based models that require authentication.

## Supported Models

The gateway supports three free, open-source Ollama models:

1. **Mistral** (`mistral`) - Fast and efficient 7B model
2. **Neural-Chat** (`neural-chat`) - Fine-tuned for conversations
3. **Dolphin-Mixtral** (`dolphin-mixtral`) - Mixture-of-Experts model with better reasoning

**Note:** These are free, open-source models that don't require authentication. If you prefer cloud-based models (kimi, minimax, glm), you'll need an Ollama subscription.

## Prerequisites

- Docker and Docker Compose
- Ollama installed locally (or will be pulled in Docker)

## Step 1: No Authentication Required

Free, open-source models don't require authentication, so you can skip the login step and proceed directly to starting the services.

## Step 2: Start the Services with Ollama

```bash
# Start with Ollama enabled
docker-compose --profile with-ollama up -d

# Or start without Ollama (default)
docker-compose up -d
```

## Step 3: Verify Ollama is Running

```bash
# Check container status
docker-compose ps

# Test Ollama endpoint
curl http://localhost:11434/api/tags

# Check gateway can reach Ollama
docker-compose exec gateway curl http://ollama:11434/api/tags
```

## Step 4: Pull Models into Ollama

Once Ollama container is running, pull the free models:

```bash
# Pull all three free models
docker-compose exec ollama ollama pull mistral
docker-compose exec ollama ollama pull neural-chat
docker-compose exec ollama ollama pull dolphin-mixtral

# Or pull individual models
docker-compose exec ollama ollama pull mistral
```

**Note:** The first pull will take some time as it downloads the models (typically 4-7 GB each).

## Step 5: Test with Web UI

1. Open http://localhost:3000
2. Paste a valid JWT token
3. Select one of the Ollama models (mistral, neural-chat, or dolphin-mixtral)
4. Send a message

## Configuration Reference

### docker-compose.yml

The Ollama service is configured with:

- **Port:** 11434 (standard Ollama port)
- **Volume:** `ollama_data` for model storage
- **Memory:** 4GB (adjustable based on your system)
- **Profile:** `with-ollama` (optional - use `--profile with-ollama` to enable)

### config.yaml

Three free models are now configured:

```yaml
- model_name: mistral
  litellm_params:
    model: ollama/mistral
    api_base: http://ollama:11434

- model_name: neural-chat
  litellm_params:
    model: ollama/neural-chat
    api_base: http://ollama:11434

- model_name: dolphin-mixtral
  litellm_params:
    model: ollama/dolphin-mixtral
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

### Model not found

```bash
# List available models in Ollama
docker-compose exec ollama ollama list

# Pull a model manually
docker-compose exec ollama ollama pull mistral

# Check model status
docker-compose exec ollama ollama show mistral
```

### Model download stuck

If a model pull seems to hang:

```bash
# Check Ollama logs for download progress
docker-compose logs -f ollama

# Restart and retry
docker-compose restart ollama
docker-compose exec ollama ollama pull mistral
```

### Out of disk space

Models can be large (4-7 GB each). Ensure you have sufficient disk space:

```bash
# Check available space
df -h

# Remove unused models to free space
docker-compose exec ollama ollama rm mistral
```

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

1. Free models don't require authentication, but if you upgrade to cloud models later:
   - Never commit `./ollama_auth/` to version control
   - Keep your Ollama token private - store it only in `./ollama_auth/`
2. Use `.env` for sensitive environment variables (API keys for OpenAI, Anthropic, etc.)
3. Regenerate tokens if they're accidentally exposed

```bash
# Already protected in .gitignore:
echo "ollama_auth/" >> .gitignore
echo ".env" >> .gitignore
```

## Next Steps

1. Start services with `docker-compose --profile with-ollama up`
2. Pull models: `docker-compose exec ollama ollama pull mistral`
3. Test models through the web UI at http://localhost:3000
4. Monitor logs for any issues: `docker-compose logs -f ollama`
5. Adjust resource limits based on performance

## Upgrading to Cloud Models

If you later want to use cloud-based models (kimi, minimax, glm):

1. Get an Ollama subscription at https://ollama.com/upgrade
2. Copy your authentication setup:
   ```bash
   cat > ./ollama_auth/config.json << 'EOF'
   {
     "apis": {
       "ollama.ai": {
         "token": "your-api-token-here"
       }
     }
   }
   EOF
   ```
3. Update `config.yaml` to use cloud models
4. Restart: `docker-compose restart gateway ollama`

For more information, visit:
- [Ollama Documentation](https://ollama.ai)
- [LiteLLM Documentation](https://docs.litellm.ai)
