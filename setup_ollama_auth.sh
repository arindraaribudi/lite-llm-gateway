#!/bin/bash

set -e

echo "╔════════════════════════════════════════════════════════════════════════╗"
echo "║                    Ollama Authentication Setup                         ║"
echo "╚════════════════════════════════════════════════════════════════════════╝"

# Create auth directory
mkdir -p ./ollama_auth
echo "✓ Created ollama_auth directory"

# Check if user wants to use existing token or login
echo ""
echo "Choose setup method:"
echo "1) Use local Ollama auth (run 'ollama login' first)"
echo "2) Manually enter authentication token"
echo ""
read -p "Select option (1 or 2): " option

case $option in
  1)
    # Copy from local Ollama installation
    if [ -f ~/.ollama/auth.json ]; then
      echo ""
      echo "Copying auth.json from ~/.ollama/..."
      cp ~/.ollama/auth.json ./ollama_auth/
      echo "✓ Auth token copied successfully"
    else
      echo ""
      echo "❌ ~/.ollama/auth.json not found"
      echo ""
      echo "To create it, run:"
      echo "  ollama login"
      echo ""
      echo "Then run this script again."
      exit 1
    fi
    ;;
  2)
    # Manual token input
    echo ""
    read -s -p "Enter your Ollama API token: " token
    echo ""

    if [ -z "$token" ]; then
      echo "❌ No token provided"
      exit 1
    fi

    cat > ./ollama_auth/config.json << EOF
{
  "apis": {
    "ollama.ai": {
      "token": "$token"
    }
  }
}
EOF
    echo "✓ Auth token saved to ollama_auth/config.json"
    ;;
  *)
    echo "❌ Invalid option"
    exit 1
    ;;
esac

# Verify auth file exists
if [ -f "./ollama_auth/auth.json" ] || [ -f "./ollama_auth/config.json" ]; then
  echo ""
  echo "✓ Authentication setup complete!"
  echo ""
  echo "Next steps:"
  echo "1. Start services with Ollama:"
  echo "   docker-compose --profile with-ollama up -d"
  echo ""
  echo "2. Pull models:"
  echo "   docker-compose exec ollama ollama pull kimi-k2.6:cloud"
  echo "   docker-compose exec ollama ollama pull minimax-m2.7:cloud"
  echo "   docker-compose exec ollama ollama pull glm-4.7:cloud"
  echo ""
  echo "3. Test in web UI:"
  echo "   http://localhost:3000"
else
  echo "❌ Authentication file not created"
  exit 1
fi

# Add to gitignore if not already there
if ! grep -q "ollama_auth/" .gitignore 2>/dev/null; then
  echo "ollama_auth/" >> .gitignore
  echo "✓ Added ollama_auth/ to .gitignore"
fi
