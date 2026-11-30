FROM python:3.12-slim
WORKDIR /opt/scheme-line
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY catalogue.py conversation.py speech.py server.py twilio_phone.py schemes.json reviewed.sha256 welcome.wav ./
COPY callbacks.py callback_otp.py spoken.py ./
COPY web ./web
USER 65534:65534
EXPOSE 8127
CMD ["python","-m","uvicorn","server:app","--host","0.0.0.0","--port","8127","--no-access-log","--ws-max-size","150000","--ws","websockets"]
