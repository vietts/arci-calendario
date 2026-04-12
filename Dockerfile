FROM python:3.12-slim

WORKDIR /app

# System deps for Playwright (fallback screenshot engine)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl fonts-liberation && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Create data & output dirs
RUN mkdir -p data output

EXPOSE 5055

CMD ["python", "app.py"]
