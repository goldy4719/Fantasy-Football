# backend/run.py
import os
from dotenv import load_dotenv

load_dotenv(override=True)

from app import create_app, ensure_schema

# Instantiate the Flask app via the factory
app = create_app()

if __name__ == "__main__":
    try:
        ensure_schema(app)
    except Exception as exc:
        print(f"[warn] Could not auto-sync schema on startup: {exc}")

    # Pull settings from .env, falling back to development defaults
    port = int(os.getenv("PORT", 5000))
    debug = os.getenv("FLASK_DEBUG", "1") == "1"

    app.run(host="127.0.0.1", port=port, debug=debug)
