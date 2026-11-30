"""Start the site.   Development:  python run.py     Production:  gunicorn -w 3 'run:app'"""
from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=False)
