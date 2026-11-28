FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY p2p_pay ./p2p_pay
RUN mkdir -p /app/data
EXPOSE 8080
# MUHIM: faqat 1 worker (navbat va Telegram sessiyasi bitta jarayonda ishlaydi)
CMD ["uvicorn", "p2p_pay.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
