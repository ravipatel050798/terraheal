import os
import time
import json
import psycopg2
import sys

# Get arguments from environment
AI_SQL = os.environ.get("AI_SQL")
TEST_PAYLOAD = os.environ.get("TEST_PAYLOAD")

# The sandbox DB connection (local to the Pod via sidecar)
POSTGRES_USER = os.environ.get("POSTGRES_USER", "postgres")
POSTGRES_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "postgres")
POSTGRES_DB = os.environ.get("POSTGRES_DB", "postgres")
POSTGRES_HOST = "localhost" # Connect to the sidecar
POSTGRES_PORT = "5432"

def get_connection():
    return psycopg2.connect(
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        host=POSTGRES_HOST,
        port=POSTGRES_PORT
    )

def wait_for_db():
    print("Waiting for sidecar PostgreSQL to be ready...")
    for i in range(30):
        try:
            conn = get_connection()
            conn.close()
            print("PostgreSQL sidecar is ready!")
            return True
        except Exception:
            time.sleep(1)
    print("PostgreSQL sidecar failed to start.")
    return False

def run_test():
    if not wait_for_db():
        sys.exit(1)
        
    print(f"Executing AI SQL:\n{AI_SQL}")
    conn = get_connection()
    cur = conn.cursor()
    
    # Apply schema mutation to our empty sandbox DB
    try:
        # First ensure the base table exists in sandbox
        cur.execute("CREATE TABLE IF NOT EXISTS sensor_data (id SERIAL PRIMARY KEY, received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);")
        conn.commit()
        
        cur.execute(AI_SQL)
        conn.commit()
        print("Schema applied successfully.")
    except Exception as e:
        print(f"AI generated invalid SQL: {e}")
        conn.rollback()
        sys.exit(1)

    # Decode JSON
    try:
        payload = json.loads(TEST_PAYLOAD)
    except Exception as e:
        print(f"Failed to parse test payload: {e}")
        sys.exit(1)

    # Test Insertion
    try:
        keys = list(payload.keys())
        # Filter out anything not part of our AI update, though ideally we insert all
        # To make it robust, dynamically build query
        columns = ", ".join(keys)
        placeholders = ", ".join(["%s"] * len(keys))
        values = [payload[k] for k in keys]

        query = f"INSERT INTO sensor_data ({columns}) VALUES ({placeholders}) RETURNING id;"
        cur.execute(query, tuple(values))
        conn.commit()
        print("Data insertion successful! AI Schema is verified.")
        sys.exit(0)
    except Exception as e:
        print(f"Data insertion failed under new schema: {e}")
        sys.exit(1)

if __name__ == "__main__":
    if not AI_SQL or not TEST_PAYLOAD:
        print("Missing required environment variables AI_SQL or TEST_PAYLOAD")
        sys.exit(1)
    run_test()
