# 医院统一身份接入

平台提供独立的「医院统一身份登录」入口。每套部署配置一个医院租户及其 OIDC 提供方。外部标识使用签发方和稳定的 `sub`，绑定到已建立的院内普通账号。姓名、工号、手机号和令牌中携带的角色不参与自动匹配。岗位和业务授权继续由院方在医院权限模块维护。

## 部署配置

先升级数据库至 `20261201_hospital_identity`。参照 `docker/hospital-dev.env.example` 配置 `HOSPITAL_SSO_*`。全部项齐备后启用 `HOSPITAL_SSO_ENABLED`。

- `HOSPITAL_SSO_TENANT_CODE` 使用正式医院租户编码。账号预先建立在该租户内。
- `HOSPITAL_SSO_ISSUER` 与 ID Token 的 `iss` 完全一致。分别填写院方提供的 HTTPS 授权端点、令牌端点和 JWKS 地址。提供方须支持授权码、PKCE S256、查询参数回调、OIDC nonce、客户端密钥 Basic 认证和带 `kid` 的 RS256 ID Token。
- `HOSPITAL_SSO_CALLBACK_URL` 使用网关对外公布的完整地址，例如 `https://portal.example.com/api/v1/system/auth/hospital-sso/callback`，并在提供方登记相同地址。
- `HOSPITAL_SSO_FRONTEND_URL` 使用前端实际站点基址及 Hash 登录路由，例如 `https://portal.example.com/web/#/login`。API 与前端须同站点，优先使用同源网关。分域时将前端源加入允许携带凭据的 CORS 配置。
- 服务端使用 Redis 保存短期、一次性的浏览器请求凭据。回调地址只传递登录结果，浏览器通过凭据 Cookie 领取平台会话。托管会话使用固定期限，默认 8 小时。

## 开通和回收

从 `backend/` 目录执行以下命令。以部署权限运行，由本院权限管理员确认账号、`sub` 和身份类型，操作人和目标账号须不同。绑定命令会提示输入 `sub`。

```bash
.venv/bin/python -m app.plugin.module_hospital.identity_admin bind \
  --operator-id 101 --user-id 203 --kind staff --reason '核对院方名册'
.venv/bin/python -m app.plugin.module_hospital.identity_admin revoke \
  --operator-id 101 --user-id 203 --reason '离职或身份停用'
```

外部专家使用 `--kind expert`，另在医院工作台为每个拟调阅项目或档案版本授予指定资源和有效期。专家账号只允许医院工作台的平台导航角色，仅使用专家业务角色授予的查看权限。原有人员转为统一身份后须重新登录。绑定撤销、用户或租户停用、托管会话到期，以及专家登录时的全部授权失效都会阻止继续访问和刷新。重新绑定或重新授予后重新登录。绑定、回收和登录成功均写入院内审计记录。

模型不可用时，可继续使用档案普通检索、条目材料检索、来源片段和受控材料调阅。问答使用仍可访问且适用的档案原文。检索和调阅均复核现行权限。

## 验收

本地使用合成 OIDC 提供方和 RSA 签名令牌验证绑定、回调、重复领取、租户边界、到期回收、重新授权和模型故障降级。正式运行需院方提供实际身份接口配置并确认人员名册，在院方环境验证登录、离职停用、专家到期以及模型故障时的有水印调阅。
