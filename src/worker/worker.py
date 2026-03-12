import os
import time
import json
import redis
import psycopg2
from openai import OpenAI
import docker

REDIS_HOST = os.environ.get("REDIS_HOST", "localhost")
REDIS_PORT = os.environ.get("REDIS_PORT", "6379")

# Production Postgres Connection
POSTGRES_USER = os.environ.get("POSTGRES_USER", "myuser")
POSTGRES_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "mypassword")
POSTGRES_DB = os.environ.get("POSTGRES_DB", "terraheal")
POSTGRES_HOST = os.environ.get("POSTGRES_HOST", "localhost")
POSTGRES_PORT = os.environ.get("POSTGRES_PORT", "5432")

# Setup OpenRouter
api_key = os.environ.get("OPENROUTER_API_KEY", "")
openai_client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=api_key
) if api_key else None
if not openai_client:
    print("WARNING: OPENROUTER_API_KEY not found. AI Schema Generation will fail.")

r = redis.Redis(host=REDIS_HOST, port=int(REDIS_PORT), db=0, decode_responses=True)

docker_client = docker.from_env()

def analyze_unknown_sensor_data(sensor_id, json_sample, error_msg):
    prompt = f"""
    You are an expert Agricultural Data Systems Administrator.
    We received this unknown JSON payload from sensor {sensor_id}:
    {json.dumps(json_sample)}
    
    The database threw this error: {error_msg}
    
    1. Infer the meaning of the fields.
    2. Respond ONLY with a standard PostgreSQL ALTER TABLE or CREATE TABLE statement. Do not wrap in Markdown formatting like ```sql.
    3. The main table is named 'sensor_data'.
    4. If the error implies missing columns, generate `ALTER TABLE sensor_data ADD COLUMN ...`
    """
    
    model_name = os.environ.get("LLM_MODEL", "google/gemini-3.0-pro")
    response = openai_client.chat.completions.create(
        model=model_name,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1
    )
    
    suggested_sql = response.choices[0].message.content.strip()
    return suggested_sql

def run_sandbox_job(ai_sql, json_payload):
    job_name = f"terraheal-sandbox-{int(time.time())}"
    print(f"Spawning local Docker Sandbox: {job_name} ...")
    
    # 1. Start Ephemeral Postgres Container
    try:
        pg_container = docker_client.containers.run(
            "postgres:15-alpine",
            name=f"{job_name}-db",
            environment=["POSTGRES_PASSWORD=postgres"],
            detach=True,
            ports={'5432/tcp': None} # bind to random port
        )
        
        # Give DB a second to initialize
        time.sleep(5)
        
        # Get the random port mapped on the host machine so tester can connect
        pg_container.reload()
        host_port = pg_container.attrs['NetworkSettings']['Ports']['5432/tcp'][0]['HostPort']
        
        # 2. Start the ephemeral Tester Script container linked to DB
        tester_container = docker_client.containers.run(
            "terraheal-tester:latest",
            name=f"{job_name}-tester",
            environment={
                "AI_SQL": ai_sql,
                "TEST_PAYLOAD": json.dumps(json_payload),
                "POSTGRES_USER": "postgres",
                "POSTGRES_PASSWORD": "postgres",
                "POSTGRES_DB": "postgres",
                "POSTGRES_HOST": "host.docker.internal", # Reaches the host's localhost where pg is mapped
                "POSTGRES_PORT": host_port
            },
            extra_hosts={"host.docker.internal": "host-gateway"},
            detach=True
        )
        
        # Wait for tester to complete and check exit code
        result = tester_container.wait(timeout=60)
        logs = tester_container.logs().decode('utf-8')
        print(f"Sandbox Logs:\n{logs}")
        
        if result['StatusCode'] == 0:
            print("✓ Sandbox Job PASSED!")
            passed = True
        else:
            print("x Sandbox Job FAILED. Bad AI schema generation.")
            passed = False
            
    except Exception as e:
        print(f"Error executing local sandbox: {e}")
        passed = False
    finally:
        # 3. Clean up the ephemeral docker containers
        print(f"Cleaning up {job_name} ephemeral containers...")
        try:
            tester_container.remove(force=True)
            pg_container.remove(force=True)
        except Exception:
            pass

    return passed

def apply_to_production(ai_sql, json_payload):
    conn = psycopg2.connect(
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        host=POSTGRES_HOST,
        port=POSTGRES_PORT
    )
    cur = conn.cursor()
    try:
        cur.execute(ai_sql)
        conn.commit()
        print("✓ Applied schema mutation to Production PostgreSQL.")
        
        keys = list(json_payload.keys())
        columns = ", ".join(keys)
        placeholders = ", ".join(["%s"] * len(keys))
        values = [json_payload[k] for k in keys]

        query = f"INSERT INTO sensor_data ({columns}) VALUES ({placeholders});"
        cur.execute(query, tuple(values))
        conn.commit()
        print("✓ Recovered quarantined payload. Data Federation successful.")
        
    except Exception as e:
        print(f"FATAL: Production insertion failed despite passing Sandbox: {e}")
        conn.rollback()
    finally:
        conn.close()

if __name__ == "__main__":
    print("TerraHeal AI Worker started. Listening to Quarantine Queue...")
    while True:
        try:
            # BLPOP blocks until an item is available
            item = r.blpop("terraheal_quarantine_queue", timeout=0)
            if item:
                data = json.loads(item[1])
                sensor_id = data.get("sensor_id")
                payload = data.get("payload")
                error_msg = data.get("error_msg")
                
                print(f"Picked up quarantined payload from {sensor_id}.")
                
                if openai_client:
                    ai_sql = analyze_unknown_sensor_data(sensor_id, payload, error_msg)
                    ai_sql_clean = ai_sql.replace("```sql", "").replace("```", "").strip()
                    print(f"Generated SQL to fix schema:\n{ai_sql_clean}")
                    
                    if run_sandbox_job(ai_sql_clean, payload):
                        apply_to_production(ai_sql_clean, payload)
                else:
                    print("No OpenAI API key. Discarding payload.")
                    
        except Exception as e:
            print(f"Worker iteration error: {e}")
            time.sleep(5)
