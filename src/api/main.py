from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
import json
import redis
import os
import psycopg2
from psycopg2.extras import Json

app = FastAPI(title="TerraHeal Ingestion API", version="1.0.0")

REDIS_HOST = os.environ.get("REDIS_HOST", "redis-service")
REDIS_PORT = os.environ.get("REDIS_PORT", "6379")

# Assume postgres connection params from db.models logic, duplicated here for simple psycopg2 usage
POSTGRES_USER = os.environ.get("POSTGRES_USER", "myuser")
POSTGRES_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "mypassword")
POSTGRES_DB = os.environ.get("POSTGRES_DB", "terraheal")
POSTGRES_HOST = os.environ.get("POSTGRES_HOST", "postgres-service")
POSTGRES_PORT = os.environ.get("POSTGRES_PORT", "5432")

r = redis.Redis(host=REDIS_HOST, port=int(REDIS_PORT), db=0, decode_responses=True)

def get_db_connection():
    return psycopg2.connect(
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        host=POSTGRES_HOST,
        port=POSTGRES_PORT
    )

@app.on_event("startup")
def startup_event():
    # Make sure default table exists if no prior schema existed 
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sensor_data (
                id SERIAL PRIMARY KEY,
                received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"Startup DB init warning: {e}")

@app.post("/ingest")
async def ingest_sensor_data(request: Request):
    """
    Ingests dynamic JSON payload. 
    Intercepts schema misalignment and queues for TerraHeal AI.
    """
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    sensor_id = payload.get("sensor_id", "unknown")

    # Try inserting directly to Postgres
    conn = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Build dynamic insert statement based on JSON keys
        keys = payload.keys()
        columns = ", ".join(keys)
        # Using %s placeholders for correct param substitution
        placeholders = ", ".join(["%s"] * len(keys))
        values = [payload[k] for k in keys]

        query = f"INSERT INTO sensor_data ({columns}) VALUES ({placeholders}) RETURNING id;"
        
        # This will fail with UndefinedColumn if the sensor sent a new property!
        cur.execute(query, tuple(values))
        record_id = cur.fetchone()[0]
        conn.commit()
        
        return {"status": "success", "record_id": record_id, "message": "Inserted directly."}

    except psycopg2.errors.UndefinedColumn as e:
        # The true magic of TerraHeal: Catching schema errors!
        print(f"[TerraHeal] Intercepted missing column for Sensor {sensor_id}: {e}")
        if conn:
            conn.rollback()
        
        # Package and ship to Redis Quarantine for AI processing
        quarantine_job = {
            "sensor_id": sensor_id,
            "payload": payload,
            "error_msg": str(e).strip()
        }
        r.lpush("terraheal_quarantine_queue", json.dumps(quarantine_job))
        
        return {"status": "quarantined", "message": "Unknown schema detected. Payload quarantined for AI mutation."}
        
    except psycopg2.errors.UndefinedTable as e:
        # Table might not exist at all yet!
        print(f"[TerraHeal] Intercepted missing table for Sensor {sensor_id}: {e}")
        if conn:
            conn.rollback()
            
        quarantine_job = {
            "sensor_id": sensor_id,
            "payload": payload,
            "error_msg": str(e).strip()
        }
        r.lpush("terraheal_quarantine_queue", json.dumps(quarantine_job))
        return {"status": "quarantined", "message": "Unknown table detected. Payload quarantined for AI mutation."}

    except Exception as e:
        print(f"General database error: {e}")
        if conn:
            conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()
