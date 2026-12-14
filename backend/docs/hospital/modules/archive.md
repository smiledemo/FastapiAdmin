# 医院档案目录与版本元数据

目录与版本迁移为 `20261125_hospital_archive`，受控文件访问迁移为 `20261125_hospital_files`，PC 与 H5 扫描采集使用 `20261125_hospital_scan`，识别和人工校对使用 `20261127_hospital_ocr`，审批、发布、归档、作废和提醒使用 `20261127_hospital_flow`，动态水印和无水印申请使用 `20261127_hospital_mark`，检索和知识索引使用 `20261127_hospital_index`，证据引用及待办处理使用 `20261127_hospital_evidence`，借阅、移交与到期复核使用 `20261127_hospital_custody`，移动扫描续传使用 `20261127_hospital_scan_resume`，统一任务和责任分工使用 `20261127_hospital_work`。模块维护责任由医院档案管理人员和平台维护团队分别承担。

## 使用

到期处置、销毁审批、调查暂停和正式档案移交使用档案页的「处置清单」。[档案处置说明](archive-disposition.md)

先按联调环境说明升级数据库，再用本租户账号进入「医院平台 → 组织与权限 → 档案采集」。权限管理员配置目录和分类，拥有目标范围的材料员可以采集文件。页面提供档案版本列表和详情，结果按当前档案查看授权过滤。[联调环境说明](../dev-environment.md)

1. 用 `foundation:manage` 账号新增根目录，再传入 `parent_id` 创建下级目录。目录编码、分类编码分别在本医院内唯一。
2. 新建档案时填写标题、目录、分类、责任科室、适用院区、密级以及需要的业务元数据。定期保管在 `retention_years` 填写正整数年限，永久保管填 `retention_permanent=true`。负责人可选，须属于本医院。新建草稿时现有范围授权支持普通和内部密级，高敏感档案需先具备单版本限时授权，授权接入随 1.2 确定。
3. 保存返回的 `archive_id`、版本 `id`、`version_no` 和 `resource_id`。新增版本使用 `archive_id` 和有权写入的 `base_version_id`，提交完整版本元数据。原版本归属、原件及校验值仍按原版本查询。
4. 按 `resource_id` 创建上传会话，写入文件并确认。确认会读回私有对象，核对 SHA-256 及字节数，再登记媒体类型和存储版本。一个版本只登记一个原件，变更原件须新增档案版本。

## PC 与 H5 采集

- 在「文件导入」选择多个文件，或通过支持文件夹选择的浏览器导入文件夹。每个文件建立一份档案，标题取自文件名，同批文件共享目录、分类、责任科室、院区和密级。
- 在「手机扫描」用后置相机连续添加页面，或从相册选取 JPEG、PNG、WebP。拖动四角确定纸张范围，按需调整顺序，再一次合并为 PDF。支持最多 12 页、原图合计 30 MiB，单页大小及合并 PDF 大小由 `MAX_FILE_SIZE` 限制，默认 10 MiB。单张图片最多 2400 万像素。PDF 生成时按 EXIF 调正方向，执行透视纠正，纠正后每页长边最多 1800 像素。
- PDF 登记为版本原件，每页原图按提交顺序以原字节保存在专用私有桶。档案详情显示原图页数，原图内部记录包含哈希、字节数、类型、所选裁边和存储版本。
- 采集页保留当前批次的重试状态。相同草稿和上传键可重放，已确认版本返回同一原件。到期未确认的扫描页和暂存 PDF 由现有档案清理任务处理。跨页面的弱网恢复和加密暂存安排在 1.10。

| 操作 | 接口 | 服务端规则 |
| --- | --- | --- |
| 读取采集配置与档案列表 | `GET /hospital/archives/intake-options`、`GET /hospital/archives?offset=0` | 采集配置随当前租户和授权返回，档案列表按 `archive:view` 过滤 |
| 建立扫描会话 | `POST /hospital/resources/{resource_id}/scans` | `archive:edit`，带 `Idempotency-Key`，提交按 PDF 页序排列的 `pages` |
| 上传扫描原图 | `PUT /hospital/resources/{resource_id}/scans/{upload_id}/pages/{position}` | `position` 从 1 起，二进制请求体按清单校验，限会话建立者和目标资源写入授权 |
| 合并并确认 | `POST /hospital/resources/{resource_id}/scans/{upload_id}/confirm` | 服务端读取并验证全部原图，生成 PDF，在同一数据库事务中登记 PDF 和原图记录 |

`pages` 每项包含 `sha256`、`byte_size`、`media_type`、`corners`。四角采用 EXIF 校正后图像的归一化坐标，依次为左上、右上、右下、左下，每个点是 `[x, y]`。确认后返回 `id`、`resource_id`、`version_id`。后续 OCR 可用既有 `read_original_for_processing` 读取该版本的合并 PDF。

## 移动弱网恢复与采集时间

- 「手机扫描」添加图片后显示未同步状态。在支持 Web Crypto 和 IndexedDB 的安全上下文中，图片、裁边、排序、表单以及上传幂等键由 AES-GCM 加密暂存。刷新后可在同一登录会话和标签页恢复，恢复时重新加载该账号的档案采集配置。8 小时后清理本地草稿。登记成功、主动清空、退出和认证失效也会清理，其中退出或认证失效同时移除会话密钥。页面关闭期间不会执行浏览器定时器，逾期草稿在浏览器再次打开应用或扫描时清理。
- 网络断开时页面提示暂停。连接恢复后点击「继续扫描上传」，按服务端回执跳过已接收的扫描页及分片。大于 1 MiB 的图片按 1 MiB 分片，最后一个分片可更短。会话有效期为 30 分钟，过期后保留同一档案草稿并建立新的临时上传会话。缺少安全上下文或浏览器暂存能力时，当前页面仍可在线上传，留存由页面内存承担。
- 档案版本详情的「扫描采集时间」分别呈现原图 EXIF `DateTimeOriginal`、浏览器选入照片时的设备时间和服务端收齐该页的时间。原图记录了拍摄时区偏移时一并保留，缺失字段显示未记录。EXIF 和设备时间用于辅助核对。服务端时间写入回执，重复上传或确认时保留首次收齐时间。既有扫描可能没有部分或全部时间字段。

### H5 复杂页面及离线采集

- 在「手机扫描」选中某张原图，可逐页开启 PDF 去阴影、按 90° 旋转或拆分书刊跨页。跨页先框住外侧四角，再用两个滑杆将虚线贴合上下书脊，左右页分别进行透视纠正，按左页、右页顺序形成 PDF。去阴影校正纸面背景亮度并保留彩色内容。原始照片、哈希和采集时间一并留存。单份 PDF 最多 12 页，跨页按两页计。版本详情显示拆分页映射，OCR 以实际 PDF 页数为建议值。明显弯曲、反光遮挡或跨页重叠的材料可分别重拍。
- 在安全上下文中，先在线进入工作台「手机扫描」，使用「准备并打开离线扫描」。同一浏览器标签页完成准备后可断网拍照、编辑、加密暂存及刷新恢复。重连后点击「返回工作台同步」，重新核对当前采集权限、目录、科室、院区和密级，再手动同步。Service Worker 的作用域在 `scan-offline/`，离线资源缓存包含专用页面及其静态脚本和样式，照片、标题、清单及回执由会话绑定的 AES-GCM 暂存管理。
- 弱网请求短暂失败会重试一次。继续同步时复用档案和上传幂等键，读取服务端回执并跳过已收到的分片。会话过期可在原草稿上自动补建上传会话。服务器任务变化时保留照片，可核对并重试原任务，或确认后另建草稿；标签页暂存版本冲突可读取已保存版本或保留当前照片另建。新任务须由用户再次确认上传。
- 手动清除、上传完成、退出、认证或授权明确失效及八小时到期均触发本机草稿清理。离线扫描页在重连后即时核对采集授权，保持在线时定期复核。设备遗失时由有权限的管理员在「在线用户」撤销相应会话，受管终端同时按院方策略远程删除站点数据。持续离线时无法收到撤销，页面按原到期时间清理，已关闭页面在再次运行时清理。院方应将支持 HTTPS、Web Crypto、IndexedDB、Service Worker、站点数据管控和远程清理的受管浏览器列入准入范围，按实际机型验证相机、加密恢复和清理。未完成验证的设备使用受控在线采集。

发布制品须包含同一应用路径下的 `scan-offline/index.html` 和 `scan-offline/worker.js`。扫描处理和授权沿用既有接口，增强参数随扫描清单保存。已有清单和一次拍照一页的档案依旧由既有参数解释，本次无需数据库迁移。

本机在隔离 PostgreSQL 与 SeaweedFS 验证了去阴影、跨页及旋转。两张原图逐字节回读一致，PDF 实测三页。Chrome 使用生产制品，在测试站点不可访问时完成加密采集和刷新，并验证重连撤销后的缓存清理。使用模拟接口另外验证了漏片续传、冲突后重试原任务、退出和到期清理。
- 暂存恢复依赖应用页面可访问和会话有效。试点的加密暂存环境为院内 HTTPS 和受管终端。浏览器关闭后由下次访问清理过期密文，未连接的设备无法即时执行远程清理。拍照入口通过设备系统选择器调起，需在试点设备上核对支持情况。

| 接口 | 用途 |
| --- | --- |
| `POST /hospital/resources/{resource_id}/scans` | 原有幂等创建和恢复入口，返回已接收页和分片回执。新清单可为每页提交 `device_at` 和 `part_hashes` |
| `GET /hospital/resources/{resource_id}/scans/{upload_id}` | 查询当前会话回执，仅对应租户、申请人和有现行编辑权的版本可访问 |
| `PUT /hospital/resources/{resource_id}/scans/{upload_id}/pages/{position}` | 使用原有整页上传方式 |
| `PUT /hospital/resources/{resource_id}/scans/{upload_id}/pages/{position}/parts/{part}` | 上传按页编号的分片。逐分片校验大小与 SHA-256，确认时再核对整页哈希，保留原图并生成 PDF |

自动清理任务删除过期会话的扫描暂存对象，并在登记成功后移除临时分片。扫描原图及 PDF 作为受控档案保留。迁移为上传会话增加可空回执字段，沿用原扫描清单和原图数据。

## 档案识别与人工校对

1. 上传并登记草稿原件后，在档案详情打开「识别与校对」，点击「开始识别」。PDF 和图片可填写预期页数，H5 合并 PDF 默认使用已留存的扫描原图页数。
2. 现有独立 Worker 在配置医院档案私有桶后轮询 PostgreSQL 队列，使用任务发起人的有效权限读取并校验原件，在结果落库前重新核验权限与档案状态。任务以档案版本和原件为来源，同一版本重复发起只产生一个任务。Worker 中断后可回收过期租约。业务失败显示可重试状态，重试及校对操作均记录审计事件。
3. PDF 优先提取已有文字层，无文字层的页面和 JPEG、PNG、WebP 图像使用本地 RapidOCR。DOCX、XLSX 和 PPTX 使用本地 Docling，另支持 UTF-8 文本。PDF 和图片的片段及规则有框表格返回页码和归一化坐标，左上为原点，框格式为 `[left, top, right, bottom]`。DOCX 定位到正文，Excel 定位到工作表与行，长表按行分段，PPTX 定位到幻灯片。有可用的 Office 版面来源时返回相应坐标。
4. 界面提示低置信度、疑似模糊、空白、重复页、页数差异，以及当前账号可查看的其他档案中的相同文件。图片清晰度与重复页属于辅助判断，复杂合并单元格、无框表和混合版面应对照来源人工核查。
5. 逐页核对文字及表格，按需补录内容并填写备注。保存时追加修订，可按序号查看历史、校对人和时间。原件与机器输出独立保存。识别与校对需要该资源的 `archive:view` 和 `archive:edit`，草稿可保存校对。已生成受控副本时，可用既有预览授权对照来源。

| 操作 | 接口 | 数据与规则 |
| --- | --- | --- |
| 读取识别状态 | `GET /hospital/resources/{id}/extraction` | 返回队列状态、页序、质量提示及已校对数量 |
| 发起识别或重试 | `POST /hospital/resources/{id}/extraction` | `expected_pages` 可选，失败重试传当前 `retry_attempt` |
| 读取页及校对修订 | `GET /hospital/resources/{id}/extraction/pages/{number}` | 页序从 1 开始，可通过 `revision` 查询历史 |
| 保存本页校对 | `PUT /hospital/resources/{id}/extraction/pages/{number}` | 提交当前 `revision`、`fragments`、`tables`、`supplement`、`note`，并发修改返回 `409` |

OCR 进程需具备 RapidOCR PP-OCRv5 的本地权重及词表，离线环境随 Worker 依赖预装。单份 PDF 最多 200 页，Excel 长表每段最多 200 行。回退到 `20261125_hospital_scan` 会删除识别任务、解析结果和校对修订，回退前先备份。

## 审批、发布、归档与作废

1. 材料员在档案详情的「审批与发布」指定审核人。默认受理期 7 天，可设为 1 至 30 天。提交须已确认原件，支持识别的格式须完成识别并保存逐页校对。提交固定版本元数据、原件 SHA-256、识别任务及各页的校对修订。待审和审核通过期间锁定草稿写入。
2. 指定审核人在「任务与消息 → 任务」打开档案，核对材料并通过或退回。审核人必须与提交人分开，每次决定都复核当前授权。提交人可撤回待审申请。退回、撤回或到期后回到草稿，再次提交会产生新审批，历史记录可查。
3. 发布归档员在档案详情发布已审核的版本。服务器复核审批快照、逐页修订和存储中的原件哈希，发布后更新当前正式版本指针。已发布版本可归档。正式资料更正时使用「新增版本」，以新文件建立草稿。
4. 作废保留原件和历史审批，立即停止从档案列表、详情、预览和下载入口取用该版本，终止待审审批及待处理的利用授权申请。当前正式版被作废时，正式版本指针清空。发布归档员可显式选定其他已批准版本。
5. 「任务与消息 → 站内消息」按收件人隔离，显示审批移交及结果、发布归档、审核到期和档案有效期。现有 Worker 在配置档案私有桶后处理提醒。审核到期前 24 小时产生一次提醒，截止后关闭待审申请并通知提交人。当前正式版在有效期结束前 30 日内及届满后各提醒一次，按北京时间判断有效日期。通知打开时复核当前权限，撤权后只保留通用消息。标为已读保留首次读取时间。

材料员使用 `archive:edit`，指定审核人使用 `archive:approve`。新增「档案发布归档员」角色包含 `archive:publish`、`archive:archive` 和 `archive:void` 独立操作。医院权限管理员通过现有授权页面按组织范围分配角色。业务操作同时检查 `archive:view`。

| 操作 | 接口 | 数据与规则 |
| --- | --- | --- |
| 查询状态、历史及候选审核人 | `GET /hospital/archive-versions/{id}/workflow`、`/approvals`、`/reviewers` | 状态返回当前 `revision` 及可用动作，历史返回固定快照，审核人按当前权限过滤 |
| 提交版本 | `POST /hospital/archive-versions/{id}/submit` | `revision`、`reviewer_id`、可选 `due_days` 和 `note` |
| 审核或撤回 | `POST /hospital/archive-approvals/{id}/decisions` | `revision`、`decision` 为 `approve`、`return` 或 `withdraw`，并提交 `reason` |
| 发布、归档、作废 | `POST /hospital/archive-versions/{id}/{action}` | `action` 为 `publish`、`archive` 或 `void`，提交 `revision` 和 `reason`。过期修订返回 `409` |
| 待办与提醒 | `GET /hospital/archives/approval-inbox`、`GET /hospital/archive-notifications`、`POST /hospital/archive-notifications/{id}/read` | 返回当前账户的待处理审批及站内提醒，支持分页和未读过滤 |

迁移回退会删除审批历史、提醒和当前正式版指针，已更新的资源公开状态及原件记录仍保留。降级前先停止业务写入并备份。

## 动态水印与无水印申请

- 在档案详情打开「预览与下载」。预览需具备 `archive:view` 和 `archive:preview`，下载需具备 `archive:view` 和 `archive:download`，且版本处于已发布或归档。上传本人使用同样的下载规则。
- 每次预览和普通下载都按当前用户生成副本，水印显示姓名、账号、科室、北京时间和追踪编号。档案原件保存在原私有对象，水印副本使用独立私有路径，既有 Worker 清理到期副本。副本大小上限 32 MiB，单份 PDF 最多 200 页。
- PDF 和图片逐页或逐张生成静态水印。DOCX、XLSX、PPTX 通过现有本地解析器生成重排的 PDF 阅读版，支持文字、表格和可用的内嵌图片。UTF-8 文本也可转成 PDF。阅读版的版式、电子签名状态及 Office 交互属性须以原格式为准。水印生成失败返回错误，原件保持私有。
- 申请无水印下载时填写用途、审批人、所需有效期与次数。有效期可申请 1 至 168 小时，次数为 1 至 10 次。待处理申请的审批期为 7 天。权限管理员按范围授予「无水印审批员」角色，指定审批人使用独立的 `archive:watermark_approve` 权限批准、拒绝或撤销，申请人可撤回待处理申请。
- 原格式领取即使已批准也会重新校验租户、下载权、领取人、用途、版本、原件、截止时间和余额。扣次、领取回执及审计在传输前提交。相同幂等键只返回领取回执。再次领取需要新键并占用新的额度。常规下载始终可单独请求带水印副本。

| 操作 | 接口 | 数据与规则 |
| --- | --- | --- |
| 带水印预览与下载 | `GET /hospital/resources/{id}/preview`、`POST /hospital/resources/{id}/downloads` | 下载提供 `purpose`，文件响应包含 `X-Archive-Trace` |
| 查看或提交申请 | `GET /hospital/resources/{id}/watermark-exemptions`、`POST /hospital/resources/{id}/watermark-exemptions` | 仅当前下载人，提交 `purpose`、`reviewer_id`、`hours`、`uses` 和幂等键 |
| 查询可用审批人 | `GET /hospital/resources/{id}/watermark-exemptions/reviewers` | 支持 `keyword` 和 `after` |
| 查询与处理审批 | `GET /hospital/archive-watermark-exemptions/inbox`、`POST /hospital/archive-watermark-exemptions/{id}/decisions` | 根据身份提供 `approve`、`reject`、`withdraw` 或 `revoke`，传 `revision`、`reason` 和幂等键 |
| 领取已批准的原格式 | `POST /hospital/resources/{id}/downloads` | 提供 `approval_id`、`purpose` 与 `Idempotency-Key`，重放时返回 JSON 回执 |

水印服务器需要中文字体。仓库 Docker 构建安装 Noto CJK，其他环境可设置 `HOSPITAL_ARCHIVE_WATERMARK_FONT` 指向可读的 CJK 字体。回退至 1.5 前先备份无水印申请、决定和领取历史。

## 关键词检索与知识索引

- 在「档案采集 → 档案检索」查询标题、档号、纸质位置、目录分类、科室和已批准的正文。可筛选目录、分类、责任科室、院区、密级、状态和有效日期。默认检索当前正式版，勾选「包含历史版本」可纳入有权查看的历史发布版与归档版。以空格分隔的关键词须全部匹配，可分别命中不同正文片段或元数据字段。
- 命中正文时展示片段摘要，点「查看相关片段」可核对原文、固定版本、页序或工作表位置与校对修订。片段的稳定 `chunk_key` 关联审批记录、档案版本、页与校对修订。分块材料来自批准快照中的已校对文字、表格和补录正文。
- 发布事务登记索引构建，现有 Worker 构建正文索引，并补建此前已经正式发布且具有批准快照的版本。档案详情显示索引状态，具备发布权限的人员可重建。元数据在正文索引构建期间仍可搜索。
- 查询在分页前同时校验 `archive:view` 与 `archive:search`，读取正文片段时再次校验。所有结果使用 `private, no-store`，应用每次查询使用当前授权。作废事务移除该版本的正文块，并持久化 Milvus 投影删除，Worker 会重试失败的同步。
- 可独立配置医院专用 Milvus 数据库。投影仅存放稳定片段键、租户与版本标识以及加盐的关键词稀疏向量，消费方通过授权片段接口读取正文。关键词搜索由 PostgreSQL 提供，Milvus 同步失败可在档案详情查看。医院索引通过独立数据库和凭据与通用知识库隔离。

| 操作 | 接口 | 数据与规则 |
| --- | --- | --- |
| 检索档案 | `POST /hospital/archives/search` | 请求体支持 `q`、`mode`、`current_only`、组织和目录筛选、`state`、`classification`、`active_on`、`offset`，每页最多 25 条 |
| 查询可用筛选项 | `GET /hospital/archives/search/options` | 仅从当前账号可检索的档案提取选项 |
| 从索引反查片段 | `GET /hospital/archive-knowledge-chunks/{chunk_key}` | 返回固定档案版本、审批、页序、修订及片段正文 |
| 查看与重建索引 | `GET /hospital/archive-versions/{id}/index`、`POST /hospital/archive-versions/{id}/index/rebuild` | 查看用 `archive:view`，重建额外检查 `archive:publish` 与正式审批快照 |

环境变量为 `HOSPITAL_ARCHIVE_MILVUS_URI`、`HOSPITAL_ARCHIVE_MILVUS_DB`、`HOSPITAL_ARCHIVE_MILVUS_TOKEN`。Milvus 库由运维预建，Worker 在该库创建并维护 `hospital_archive_chunks_v1`。回退至 1.6 会删除 PostgreSQL 索引和分块。专用 Milvus 投影以独立部署资产管理。

## 证据引用、待办和审计查询

1. 在「档案采集 → 档案版本详情 → 证据引用」打开选择器，可检索当前正式版与历史版本，选取整版或正文片段，填写理由后提交候选引用。拥有目标档案审核权并能读取来源的另一账号可确认或舍弃。档案提交时把当前草稿修订中已确认的引用 ID 纳入审批快照。退回后通过修订下拉框查看此前的引用，新的草稿修订可重新选择。
2. 「任务与消息 → 任务」支持按待我处理、我提交的和待办状态筛选。审核人可开始处理并打开档案完成通过或退回；提交人可对仍在受理期内且受理人有权处理的审批发送一次站内催办。撤回、作废或到期的待办计入已取消。
3. 安全审计员通过「组织与权限 → 审计」按精确操作编码、操作者编号、对象编号和时间区间查询。可按 `evidence.confirm` 复核证据确认，按 `work_item.start` 或 `work_item.remind` 复核开始处理与催办，按 `archive.approval.decision` 复核审批决定。请求关联编号随新请求的审计事件保存。

| 接口 | 使用与权限 |
| --- | --- |
| `GET /hospital/evidence-references` | 按 `target_kind`、`target_id` 和可选的 `target_revision` 查看目标证据。当前适配 `archive`，目标编号为档案版本 ID |
| `POST /hospital/evidence-references` | 提交目标修订、来源版本、可选 `chunk_key` 及理由。使用 `Idempotency-Key`，重放先复核权限，同键异参返回 409 |
| `GET /hospital/evidence-references/{id}` | 按现行目标查看权访问。来源权限独立复核，来源不可见时隐藏来源版本、审批编号、定位及引用理由 |
| `POST /hospital/evidence-references/{id}/confirm` | 提交 `target_revision` 和 `decision`，取值 `confirm` 或 `discard`。同一审核人重放同一决定时返回既有结果 |
| `GET /hospital/work-items` | 使用 `responsibility`、`status`、`offset` 筛选，返回档案审批待办。受理关系与业务权限在分页前过滤 |
| `POST /hospital/work-items/{id}/actions` | 提交 `revision` 与 `action`，支持 `start`、`remind`、`approve`、`return`。通过和退回须附理由，复用档案审批事务 |
| `GET /hospital/foundation/audit` | 仅本租户 `foundation:audit` 可查。支持 `action`、`actor_id`、`target_id`、`from_at` 和 `until_at`，时间须携带时区，起始包含、结束排除 |

`evidence-picker.vue` 通过 `v-model` 控制开关，以 `select` 事件交付档案版本和可选的片段键。评审和会议模块可用同一选择器，由服务端接入各自目标修订的查看、编辑及审核规则。引用持久化来源审批编号和片段定位（页或工作表标签、校对修订、区段及偏移），无需依赖实时索引中的片段行。索引重建、版本替换和来源作废均保留历史引用，来源权限或状态变化即时影响读取。待办直接从审批记录生成，沿用审批、作废和到期状态。

迁移为既有审批补充可空的开始处理与催办时间。降级会移除引用数据及这两个时间字段，已有审批快照中的引用编号会保留。包含业务数据的环境回退前应备份引用记录。


## 借阅、移交与到期复核

- 在「档案采集 → 档案版本详情 → 借阅与移交」选择电子或纸质借阅，填写用途和归还截止日，指定经办审核人。审核人批准后登记发放。同一版本的纸质原件只能有一笔已发放未归还的借阅。纸质归还由保管人员登记，电子借阅由借阅人或保管人员办结。电子借阅是利用登记，预览、下载及水印沿用档案原有权限。
- 保管人员登记移交时指定不同的接收人、接收位置和业务依据。接收人审批并确认收到纸质原件后，新位置生效。档案详情保留该版本形成时登记的位置，保管面板显示当前纸质位置。每条移交记录保留原位置、目的位置、发起人、接收人和确认时间。纸质原件借出期间可提交移交申请，待归还后确认接收。电子版本和文件访问继续沿用档案原有流程。
- 在档案列表上方打开「借阅移交与复核」。待处理页汇集本人申请和受理事项，也为保管人员提供纸质归还入口。「到期复核」列出当前正式版本中 30 日内到期及已到期的记录。保管人员发起后，由另一经办审核人确认继续使用或安排替换版本，并指定下次复核日。系统保留原版本有效期，将该日期用于后续复核与提醒。替换时使用现有新增版本和审批发布流程。
- 日期按北京时间计算，借阅截止日当日仍可办理。Worker 对未发放的到期借阅自动关闭，对已发放的借阅发送即将到期及逾期提醒并保留归还入口。作废档案终止待审或待发放申请以及已发放的电子借阅。纸质原件已经借出时，保管人员可在全局办理页凭保管记录登记实物归还，页面仅展示办理所需的记录、位置和截止日期。

| 接口 | 使用与权限 |
| --- | --- |
| `GET /hospital/archive-versions/{version_id}/custody` | 返回指定版本的借阅、移交和复核记录、当前纸质位置及复核日期。须有档案查看权，业务记录按本人申请或保管权限展示 |
| `GET /hospital/archive-versions/{version_id}/custody/reviewers` | 按人员姓名或账号搜索当前可经办的人员 |
| `POST /hospital/archive-versions/{version_id}/custody` | 使用 `Idempotency-Key` 提交 `loan`、`transfer` 或 `review`。移交和复核须有该版本的 `archive:custody` |
| `POST /hospital/archive-custody/{record_id}/actions` | 按期望修订提交 `approve`、`reject`、`cancel`、`issue` 或 `return`。服务端校验处理责任、权限与业务状态 |
| `GET /hospital/archive-custody` | `mode=work` 返回可见的未结记录，`mode=reviews` 返回保管权限范围内的待复核版本 |

迁移为具有查看和归档操作的标准「档案发布归档员」角色补充 `archive:custody`。借阅、移交、复核及归还均固定关联档案版本，审批、发放、归还、过期和作废动作保留审计。降级会删除保管记录表，包含业务数据的环境回退前应备份。

## 统一任务、消息及责任分工

- 在「档案采集 → 任务与消息」筛选档案审批、无水印审批、借阅、移交和到期复核。任务按审批期限排序并按现行授权过滤，显示待处理、处理中、已完成或已取消。任务状态由对应业务记录提供，列表可跳到该项记录。历史审批消息打开原审批记录，表单操作只适用于当前可办理的审批。
- 送审时，提交人担任主责，可指定审核人、替补和最多十名协同人。角色须为不同账号，协同人需要该档案的查看和编辑权限，审核人与替补需要查看和审核权限。责任关联本次提交修订，有效期为提交到受理截止，审批结束时关闭。协同人按选择顺序确认。审核可退回修改，审核通过前须完成所列协同。重新提交记录新一轮责任与协同。
- 主责可向当前审核人发送一次催办，也可填写原因将待办升级给预先指定的替补。升级记录保留原审核人，替补启用后负责后续审核，原受理截止时间继续适用。审核开始、协同确认、催办和升级均可按操作在审计页查询。
- 站内消息记录送达和每个收件人的首次已读时间，重放保留原时间。同一通知事件按租户和收件人去重。列表和消息关联入口会复核当前权限，撤权后只显示通用提示。院内外部通知渠道的部署和回执按后续计划联调。

| 接口 | 使用与权限 |
| --- | --- |
| `GET /hospital/work-items` | 可按 `kind`、`status`、`responsibility` 和 `offset` 筛选。可选责任包括 `assigned`、`submitted`、`collaborator`、`substitute`。跨业务使用 `work_id` 区分记录 |
| `POST /hospital/work-items/{work_item_id}/actions` | 对档案审批使用期望 `revision`，支持开始、协同确认、催办、升级、审核通过及退回。升级须附原因。无水印及保管事项通过相应业务审批入口办理 |
| `GET /hospital/notifications`、`GET /hospital/notifications/{notice_id}` | 本租户收件人查询消息列表和关联详情。详情在打开时重新判断目标权限 |
| `POST /hospital/notifications/{notice_id}/read` | 按收件人保存首次已读时间。原有 `/archive-notifications` 接口继续可用 |
| `POST /hospital/archive-versions/{version_id}/submit` | 原有送审接口可附 `substitute_id` 和有序的 `collaborator_ids`。同一版本、同一审批修订的责任随审批记录保存 |

迁移为现有审批加入可空的替补和升级时间，并建立协同责任记录。已提交的历史审批按原审核人继续处理。包含已启用替补或未完成协同的环境回退前，应先处理在办审批并备份责任数据。

## 接口与权限

以下路径在网关 API 前缀下使用平台响应格式。创建档案及追加版本必须带 `Idempotency-Key`，同一租户、操作者和键重复提交同样参数时返回原版本，改变参数返回 `409`。重放仍需当前写入权限。

| 操作 | 接口 | 服务端规则 |
| --- | --- | --- |
| 新增目录或分类 | `POST /hospital/archives/directories`、`POST /hospital/archives/categories` | 本租户 `foundation:manage`，父目录须在本租户 |
| 查询目录或分类 | `GET /hospital/archives/directories`、`GET /hospital/archives/categories` | 本租户管理授权或有效档案查看、编辑允许绑定，返回租户内的目录与分类，支持 `offset` |
| 新建档案及第一版 | `POST /hospital/archives` | 目标资源适用 `archive:edit`，校验目录、分类、科室、院区和负责人归属 |
| 新增版本 | `POST /hospital/archives/{archive_id}/versions` | 基准版本与新增版本均须 `archive:edit`，基准版本须属指定档案。返回版本编号及授权资源 ID |
| 查询版本历史和元数据 | `GET /hospital/archives/{archive_id}/versions`、`GET /hospital/archive-versions/{version_id}` | `archive:view` 按版本过滤后分页，详情找不到可见版本时返回 `404` |
| 登记原件元数据 | 后端 `ArchiveService.register_original` | 复核 `archive:edit`，仅草稿首次登记，存储位置仅用于内部调用 |

版本响应中的 `original` 提供校验值、大小及媒体类型。对象桶、键和存储内部版本留在持久层。审核、发布及归档流程在 1.5 接入。

### 受控文件接口

以下路径均从 `/hospital/resources/{resource_id}` 开始。使用已认证的医院账号及固定版本资源 ID。

| 接口 | 请求及结果 | 服务端规则 |
| --- | --- | --- |
| `POST /uploads` | JSON 为 `sha256`、`byte_size`、`media_type`，加 `Idempotency-Key`。返回 `upload_id` 和截止时间 | `archive:edit`。首次创建须为未登记原件的草稿。同一账号、资源和键的相同请求返回同一会话 |
| `PUT /uploads/{upload_id}/content` | 以 `application/octet-stream` 发送文件字节，大小上限沿用 `MAX_FILE_SIZE` | 会话绑定租户、资源和发起人。先鉴权，再校验长度和 SHA-256，写入服务端分配的私有对象键 |
| `POST /uploads/{upload_id}/confirm` | 读回并核验私有对象，返回原件记录 `id`、`resource_id` 与 `version_id` | 同一会话确认可重放，写入前再次检查权威状态。同一版本并发确认只能登记一个原件 |
| `GET /preview` | 返回内联水印副本，支持 PDF、PNG、JPEG | 同时校验 `archive:view` 和 `archive:preview`。迁移为具备查看权限的内置档案角色增加预览操作，自定义角色沿用原配置 |
| `POST /downloads` | JSON 为 `purpose`，成功时返回带水印附件 | 同时校验 `archive:view` 和 `archive:download`，档案须处于已发布或归档状态 |

预览和下载默认交付为本次请求、当前用户、固定版本及操作生成的动态水印副本。获批原件通过原格式领取流程交付。文件响应禁止缓存，所有文件交付经授权代理。上传会话默认 30 分钟有效，已确认会话仍支持幂等重放。过期且未确认的会话返回 `410`。

## 实现与迁移

- `hospital_archive` 提供主档案 ID。`hospital_archive_version` 保存版本号、基准版本、目录分类、文号、形成时间、有效期、负责人、保管期限及纸质位置。责任科室和创建人分别记录，历史快照保存当时的科室编码、名称、上级及适用院区。
- 每个版本登记独立的 `hospital_resource`，单一院区的既有资源继续用原字段。新增档案由 `hospital_resource_campus` 保存多个适用院区，在统一授权内按匹配的院区判断，任一匹配的显式禁止优先。
- 新版本以主档案行锁串行分配版本号，版本和对应资源、院区关系、审计同事务写入。上传服务使用专用 S3 桶和账号。应用写入的原件对象键由服务端分配，重试遇到已写入的键时读取并校验原字节。确认后的原件元数据引用存储版本（服务支持时）。正式环境按保管制度配置对象版本和存储端保留策略。
- Worker 接入时从已验证的任务记录构建 `ArchiveFileService`。原件读取按用途检查 `archive:edit` 或对应的利用操作，登记副本和领取前重新鉴权。水印生成器复用这些后端方法。
- 运维可运行 `.venv/bin/python -m app.plugin.module_hospital.archive.cleanup` 清理到期未确认的上传及到期副本。清理不处理已确认原件。受控副本独立位于 `renditions/`，环境可为该前缀配置过期策略清理异常退出后未登记的对象。
- 从 `20261125_hospital_files` 回退会删除上传会话和副本元数据，保留已确认原件元数据和私有对象。回退前暂停文件写入、备份并清点待处理对象。
- 从 `20261125_hospital_scan` 回退会删除扫描清单和原图映射，私有对象及已登记的 PDF 元数据仍在。回退前暂停采集并备份扫描元数据。
- 迁移依赖 A2 的 `20261125_hospital_grant_req`。降级会丢失档案目录、版本及原件元数据，并将相关授权资源标记为作废。降级前备份，升级与回退使用对应版本的应用代码。

## 验证

`backend/tests/test_hospital_archive.py` 覆盖目录和分类、跨租户及责任科室边界、版本元数据及基准版本、幂等重放、跨院区显式禁止、原件重复登记与不可覆盖。PostgreSQL 验证还检查并发重放、并发追加版本、迁移升级和保留既有资源权限的回退。

`backend/tests/test_hospital_archive_files.py` 覆盖跨租户和会话所有权、错误大小和校验值、上传确认回放、预览和下载分权、读取过程撤权、到期清理与原件保留。隔离 PostgreSQL 及 SeaweedFS 实测验证迁移回退保留已确认原件、匿名及通用 S3 凭据受到原件隔离策略约束。

`backend/tests/test_hospital_archive_scan.py` 覆盖 EXIF 调正、透视纠偏、页序、原图逐字节保留、跨租户和会话隔离、失败重试及到期清理。隔离 PostgreSQL 和 SeaweedFS 已验证扫描迁移往返、并发确认和原图私有访问。

Chrome 已模拟拍照选图和相册选图，验证页序、四角参数及文件夹导入的请求。手机浏览器调起系统相机待真机验证。

`backend/tests/test_hospital_archive_extraction.py` 验证文字框、规则表格坐标、工作表行分段、质量提示、跨租户和只读授权、并发排队及校对、租约恢复与过期占用隔离、失败重试、撤权和历史修订。隔离 PostgreSQL 和 SeaweedFS 已验证扫描迁移升级到识别版本、回退再升级，以及原件读写链路。Chrome 已模拟逐页修改文字和单元格。RapidOCR 实测拍照图片与扫描 PDF，Docling 实测山东巡查 DOCX 和三级医院评审指标 XLSX。评审指标表共 1501 行，按 8 段保留。

`backend/tests/test_hospital_archive_workflow.py` 验证租户范围、受理人与提交人分离、指定审批人撤权、并发提交、提醒去重、原件损坏拒绝发布、正式版本指针切换以及作废后现有受控副本停止交付。

`backend/tests/test_hospital_archive_watermark.py` 验证逐页水印、Office 转换、上传人默认水印、审批权限、用途及版本隔离、损坏原件事务回滚、到期与撤销、幂等回执和并发扣次。已用隔离 PostgreSQL 和 SeaweedFS 验证迁移往返、原件哈希与专用私有交付。

`backend/tests/test_hospital_archive_search.py` 验证发布快照、跨页与元数据组合搜索、权限过滤分页、历史版和有效期筛选、片段溯源、即时撤权、手工重建、迁移前版本补建和投影重试。隔离 PostgreSQL、SeaweedFS 与 Milvus 验证真实稀疏向量可回查片段键、作废删除投影，以及数据库迁移往返。Chrome 验证关键词、历史版本筛选和片段跳转。
