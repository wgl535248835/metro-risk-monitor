# 云部署用镜像：纯标准库，不装任何第三方包
FROM python:3.12-alpine

WORKDIR /app

# 只拷运行必需的东西（截图、文档、tests 不进镜像）
COPY app.py db.py ./
COPY static ./static

# 云平台会注入 PORT；监听 0.0.0.0 才能被外网访问；容器里没有浏览器
ENV METRO_HOST=0.0.0.0 \
    METRO_NO_BROWSER=1

EXPOSE 8000

# 首次启动自动建库、造演示数据、生成管理员账号
CMD ["python", "app.py", "--no-browser"]
