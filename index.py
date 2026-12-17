"""Vercel entry point. Production settings come from the project's environment variables."""
from app import create_app
from services.config import load_dotenv

load_dotenv()
app = create_app()
