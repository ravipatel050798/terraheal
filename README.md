# TerraHeal: Autonomous Data Federation & Schema Mutator

TerraHeal is an autonomous data ingestion pipeline designed for agricultural research environments where dynamic, unknown IoT sensor payloads frequently break traditional database schemas.

By leveraging Kubernetes orchestration and an AI-driven background worker, TerraHeal intercepts unknown JSON payloads, quarantines them in Redis, and prompts an LLM to generate the appropriate PostgreSQL schema mutation. Crucially, before applying the mutation to production, it dynamically spins up an ephemeral Kubernetes `Job` containing a Sandbox DB to safely test the generated SQL. If the test passes, the mutation is applied to production and the data is successfully federated.

## Architecture
1. **FastAPI Ingestion Endpoint:** Receives high-velocity IoT payload data. If the JSON structure doesn't match the existing PostGIS database, it throws a `ProgrammingError`. FastAPI catches this and queues the payload to Redis.
2. **Redis Quarantine:** Stores unmatched payloads safely.
3. **AI Worker (Python):** Listens to Redis. Wraps the unknown JSON and the DB error into an engineering prompt for OpenAI (or a local LLM).
4. **Kubernetes Ephemeral Sandbox:** The AI Worker uses the `kubernetes` Python client to spawn a temporary K8s Job with two sidecar containers: an empty Postgres DB, and a `sandbox_test.py` script. It attempts to apply the AI's SQL to the empty DB.
5. **Production Merge:** If the Sandbox Job exits with status `0`, the Worker applies the SQL mutation to the main Production Postgres cluster.

## Running Locally on Mac (Docker Desktop / Minikube)

### Prerequisites
1. Ensure Kubernetes is running locally (Enable it in Docker Desktop settings, or run `minikube start`).
2. Have an OpenRouter API key ready.

### Deployment Instructions
Deploying TerraHeal locally is fully automated.

1. **Set your OpenRouter API Key in Kubernetes**
   Since the AI worker needs it to generate the schema, we must load it as a secure Kubernetes Secret before deploying:
   ```bash
   kubectl create secret generic openrouter-secret --from-literal=api-key="YOUR_OPENROUTER_API_KEY_HERE"
   ```

2. **Run the Deployment Script**
   Execute the deployment bash script. It will build the three Docker containers and apply all Kubernetes manifests directly to your local cluster:
   ```bash
   ./build_and_deploy.sh
   ```

3. **Verify Deployment**
   Check that all PostgreSQL, Redis, API, and Worker pods are running:
   ```bash
   kubectl get pods
   ```

### Testing the "Self-Healing" Magic
You can test the system's ability to mutate its own database in real time.

**Step 1. Check API Status**
The FastAPI service is mapped to NodePort `30080`.
```bash
curl http://localhost:30080/docs
```

**Step 2: Inject a Standard Payload**
This is a standard payload that fits an empty DB:
```bash
curl -X POST http://localhost:30080/ingest \
  -H "Content-Type: application/json" \
  -d '{"sensor_id": "test_01"}'
```

**Step 3: Inject an UNKNOWN Payload**
Send data the database has never seen before!
```bash
curl -X POST http://localhost:30080/ingest \
  -H "Content-Type: application/json" \
  -d '{"sensor_id": "drone_01", "soil_moisture_pt": 43.2, "temperature_c": 22.1, "battery_status": "GOOD"}'
```
You will immediately get a "quarantined" response from FastAPI.

**Step 4: Watch the AI work via Kubernetes Logs**
Instantly run this command to watch the AI Worker analyze the unknown payload, call OpenAI, and launch the Sandbox Test:
```bash
kubectl logs -f deploy/terraheal-worker
```
Once the log says "Applied schema mutation to Production", if you send the exact same payload from Step 3 again, it will successfully insert into the database directly!
