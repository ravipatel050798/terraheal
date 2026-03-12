#!/bin/bash
echo "Creating Kubernetes Secret for OpenRouter API Key..."
kubectl create secret generic openrouter-secret --from-literal=api-key="YOUR_OPENROUTER_API_KEY_HERE"
echo "Secret created!"
