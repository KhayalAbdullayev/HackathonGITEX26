#!/usr/bin/env bash
# Starts the GovEase demo UI at http://localhost:8501 and restarts it if it stops.
# Re-run after refreshing aws_creds.sh so the UI picks up the new session credentials.
set -u
cd "$(dirname "$0")/.."

# Stop an earlier copy so the port is free and old credentials are dropped
pkill -f "streamlit run ui/app.py" 2>/dev/null || true
sleep 1

source ./aws_creds.sh
aws sts get-caller-identity --region us-west-2 --no-cli-pager >/dev/null \
  || { echo "AWS credentials are invalid or expired. Update aws_creds.sh and run again."; exit 1; }

echo "GovEase UI: http://localhost:8501  (Ctrl+C to stop)"
while true; do
  uv run --quiet --python 3.12 --with streamlit --with boto3 \
    streamlit run ui/app.py --server.headless true --server.port 8501
  echo "UI stopped; restarting in 3 seconds..."
  sleep 3
done
