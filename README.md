# GPU-Aware Load Balancing for LLM Inference

A demo comparing **standard round-robin** load balancing against **GPU-aware** load
balancing (queue depth + KV-cache usage + GPU tier weighting) across heterogeneous
vLLM backends on GKE (NVIDIA L4 and T4 GPUs).

A small FastAPI router sits in front of two vLLM deployments and streams tokens
back to a browser UI, showing which backend served each request and the
time-to-first-token (TTFT) for each routing mode.

## How it works

- `app/server.py` — the router. Exposes `/chat/stream` (SSE) and `/status`.
  Two routing modes:
  - `round_robin` — alternates requests between backends.
  - `gpu_aware` (default) — scores each backend using running requests, queued
    requests, KV-cache utilization (scraped from vLLM's Prometheus `/metrics`
    endpoint), and a per-tier weight, then routes to the lowest-scored backend.
- `app/index.html` — single-page UI to send prompts, run a mixed burst
  (1 heavy + 6 short prompts), and watch per-backend load in real time.
- `k8s/` — Kubernetes manifests for the router and the two vLLM backends
  (`vllm-l4.yaml`, `vllm-t4.yaml`), each pinned to a GPU node pool via
  `nodeSelector`/`toleration`.
- `terraform/` — provisions a GKE cluster with three node pools: a small CPU
  pool plus spot L4 and T4 GPU pools (both scale to zero when idle).

## Run it locally (no GPU or cloud required)

The router has a `MOCK_MODE` that simulates backend load/latency so you can try
the UI without any GPUs or cloud resources.

```bash
cd app
pip install fastapi uvicorn httpx
MOCK_MODE=true uvicorn server:app --reload --port 8000
```

Open `http://localhost:8000` and try both routing modes with the "Run Mixed
Burst" button.

You can also run it in a container:

```bash
cd app
docker build -t gpu-lb-router .
docker run -p 8000:8000 -e MOCK_MODE=true gpu-lb-router
```

## Deploy for real on GKE

### Prerequisites

- A GCP project with billing enabled and the GKE API enabled
- [`terraform`](https://developer.hashicorp.com/terraform/install), `gcloud`,
  and `kubectl` installed and authenticated (`gcloud auth login` +
  `gcloud auth application-default login`)
- `docker` for building the router image

### 1. Provision the GKE cluster

```bash
cd terraform
terraform init
terraform apply -var="project_id=<YOUR_GCP_PROJECT_ID>"
```

This creates a GKE cluster (`gpu-lb-demo`) with a default CPU node pool and two
GPU node pools (`l4-spot-pool`, `t4-spot-pool`) using spot VMs that
autoscale from 0 to 1 node. **GPU quota must be available in your project/region
for this to succeed.**

Get cluster credentials:

```bash
gcloud container clusters get-credentials gpu-lb-demo --zone us-central1-a --project <YOUR_GCP_PROJECT_ID>
```

### 2. Build and push the router image

```bash
gcloud artifacts repositories create gpu-lb-repo --repository-format=docker --location=us-central1
cd app
docker build -t us-central1-docker.pkg.dev/<YOUR_GCP_PROJECT_ID>/gpu-lb-repo/gpu-lb-router:latest .
docker push us-central1-docker.pkg.dev/<YOUR_GCP_PROJECT_ID>/gpu-lb-repo/gpu-lb-router:latest
```

Update the `image:` field in `k8s/router-ui.yaml` with your project ID.

### 3. Deploy to the cluster

```bash
kubectl apply -f k8s/vllm-l4.yaml
kubectl apply -f k8s/vllm-t4.yaml
kubectl apply -f k8s/router-ui.yaml
```

Wait for the vLLM pods to pull the model and become ready (`kubectl get pods
-w`), then port-forward the router:

```bash
kubectl port-forward svc/chat-router 8000:80
```

Open `http://localhost:8000`.

### 4. Tear down

GPU nodes are not cheap — destroy everything when you're done:

```bash
kubectl delete -f k8s/
cd terraform
terraform destroy -var="project_id=<YOUR_GCP_PROJECT_ID>"
```

## Notes

- Both vLLM deployments serve `Qwen/Qwen2.5-1.5B-Instruct` by default — small
  enough to run on a single L4/T4. Change the `--model` arg in the k8s
  manifests to try a different model.
- `terraform.tfstate` and the `.terraform/` provider cache are gitignored —
  never commit Terraform state, as it can contain cluster credentials in
  plaintext.
