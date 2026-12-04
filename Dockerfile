# --- 1) build the notification bundle (React + react-hot-toast) ---------------------------------
FROM node:20-slim AS toast
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/toast-entry.jsx ./
RUN npx esbuild toast-entry.jsx --bundle --minify --format=iife --target=es2020 --jsx=automatic \
      --define:process.env.NODE_ENV='"production"' --outfile=/build/toast.js

# --- 2) the app ------------------------------------------------------------------------------------
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8000
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
COPY --from=toast /build/toast.js static/toast.js
# PDF fonts (free DejaVu licence) are downloaded here rather than stored in git
RUN python -c "import compile; compile.ensure_fonts()"
EXPOSE 8000
# one worker: the background scheduler and quiz builder live inside the process
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
