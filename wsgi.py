"""
Replit 배포에서 gunicorn 이 여는 입구 (.replit 의 [deployment] run 참고)

  gunicorn --bind 0.0.0.0:5000 --threads 8 wsgi:app

내 PC 에서는 python app.py 로 켠다.
"""
from app import app, warm_up

warm_up()      # 켜자마자 게임 목록을 미리 읽는다 (salkka.db 가 없으면 배포용 압축본을 먼저 푼다)
