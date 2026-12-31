# Optional container run. No dependencies to install: Python stdlib only.
# NOTE: Docker was not available in the environment where this project was
# built, so this image definition is provided untested. The supported way to
# run the project is plain Python (see README).
FROM python:3.12-slim

WORKDIR /app
COPY app ./app
COPY tests ./tests

ENV APP_DB_PATH=/data/app_support.db
VOLUME ["/data"]
EXPOSE 8000

# Seed on first start (idempotent), then serve the dashboard.
CMD ["sh", "-c", "python3 -m app seed && python3 -m app serve --host 0.0.0.0 --port 8000"]
