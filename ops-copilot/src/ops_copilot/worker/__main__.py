import uvicorn

uvicorn.run("ops_copilot.main:create_app", factory=True, host="0.0.0.0", port=8080)
