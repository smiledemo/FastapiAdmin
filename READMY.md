- 前端
取消强制pnpm
- 后端
调整python版本大于等于3.12

- docker
启动docker，不拉取线上镜像
docker compose up --pull never 

docker compose up --build -d

- 删除docker镜像
查找使用该镜像的容器
docker ps -a --filter ancestor=yuxi-api:0.7.1

docker stop <容器ID>
docker rm <容器ID>

git 
git pull --no-rebase

- 每次接口请求时，都默认开启事务和占用数据库连接，后续可进行优化，拆分带事务和数据库连接的、不带二者的

- 后端启动
uv run main.py run --env=dev

- worker启动
uv run main.py worker --env=dev

- 前端启动
nvm use 20.19.0
frontend/web
npm run dev

- docker
查看捕获容器内进程输出到 stdout/stderr 的内容
docker logs --tail 100 api-dev

进入容器内部
docker exec -it api-dev /bin/bash

yuxi中docker改动，删除build
  worker:
    build:
      context: .
      dockerfile: docker/api.Dockerfile
    image: yuxi-api:${YUXI_VERSION:-0.7.1.dev1}
    container_name: worker-dev

- neo4j
http://localhost:7474