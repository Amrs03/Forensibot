# Web page + agent in one container. The API key is passed at run time, never baked into the image:
#   docker build -t forensibot .
#   docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... -e FORENSIBOT_ACCESS_CODE=choose-one forensibot
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY forensibot ./forensibot
RUN python -m forensibot synth samples
ENV FORENSIBOT_OUTPUT_DIR=/data
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "forensibot", "serve", "--host", "0.0.0.0", "--port", "8000"]
