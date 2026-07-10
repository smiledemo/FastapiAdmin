- 前端
取消强制pnpm
- 后端
调整python版本大于等于3.12

- docker
启动docker，不拉取线上镜像
docker compose up --pull never 

git 
git pull --no-rebase

- 每次接口请求时，都默认开启事务和占用数据库连接，后续可进行优化，拆分带事务和数据库连接的、不带二者的

- 后端启动
uv run main.py run --env=dev

- 前端启动
nvm use 20.19.0
frontend/web
npm run dev
