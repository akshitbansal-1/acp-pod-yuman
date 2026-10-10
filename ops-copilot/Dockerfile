FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn", "ops_copilot.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
