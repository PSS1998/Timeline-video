FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY main.py timeline.py render.py helsinki.py video.py globe.py itinerary.py ./
COPY assets/ ./assets/
WORKDIR /work
ENTRYPOINT ["python", "/app/main.py"]
