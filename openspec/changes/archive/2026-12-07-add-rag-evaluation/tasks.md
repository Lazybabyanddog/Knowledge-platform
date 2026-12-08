# Tasks

## 1. 依赖与配置

- [x] 1.1 在 `backend/pyproject.toml` 新增 `ragas` 并锁定版本，验证 `pip install -e .` 成功且 `import ragas` 可用
- [x] 1.2 在 `backend/app/core/config.py` 新增评估模型（judge）配置字段（provider/model/api_key/base_url/timeout/并发上限），验证 Settings 能解析新增环境变量
- [x] 1.3 把 `retrieval_service._SYSTEM_PROMPT` 迁至 `infra/llm/prompts.py` 并赋予版本常量，验证迁移后 `/ask` 输出与迁移前逐字一致

## 2. 数据模型与迁移

- [x] 2.1 在 `domain/enums.py` 新增 question_type（六类）、risk_level、sample_source、eval_task_status、review_status 等 `StrEnum`，验证枚举单测通过
- [x] 2.2 新增 `eval_dataset` / `eval_sample` 模型与 Alembic 迁移，验证 `alembic upgrade head` 成功且表结构符合 design D6
- [x] 2.3 新增 `eval_task` / `eval_result` / `eval_review` 模型与迁移，验证迁移为 expand-only 且 `scripts/check_migrations.py` 门禁通过

## 3. 数据集管理

- [x] 3.1 实现数据集/样本 service + repository（增删改、版本递增、样本 disabled 软删），验证版本递增与软删单测通过
- [x] 3.2 实现样本批量导入（逐条校验、非法样本报错不影响合法样本），验证导入覆盖六类 question_type 与非法行
- [x] 3.3 实现从 `qa_record` 回灌样本（选问题补标准答案，记录 source_ref），验证回灌样本 source 与溯源正确
- [x] 3.4 实现数据集/样本 API 路由与前端 API 封装，验证接口 CRUD 与导入测试通过

## 4. 评测执行器（阶段 1）

- [x] 4.1 实现评测执行器：复用 `RetrievalService.search_with_vector` + `build_ask_messages` + 生成逻辑，逐步留痕，验证给定问题产出与生产 `/ask` 口径一致
- [x] 4.2 实现无答案样本执行与拒答判定，验证「拒答」「应拒未拒」两条路径
- [x] 4.3 实现 `eval_result` 阶段 1 落库（问题/召回片段/答案/耗时/命中数等执行轨迹），验证落库字段完整

## 5. ragas adapter 与指标计算（阶段 2）

- [x] 5.1 用 ragas `llm_factory`/`OpenAIEmbeddings` 绑定评估模型端点（judge 与生成解耦），验证真实打分可用且 max_tokens 足量不截断
- [x] 5.2 实现指标计算 service（五件套，correctness/relevancy 可关），验证单样本各指标分数与判定理由产出
- [x] 5.3 实现无答案问题独立口径（不跑五件套，仅填 `no_answer_correct`），验证口径正确且不产生噪声分数

## 6. 评测任务编排

- [x] 6.1 实现 `eval_task` service（两阶段 execute、幂等、Redis 锁、attempt 防旧覆盖），验证复用 parse_task 模式
- [x] 6.2 实现 Celery 薄任务入口与两阶段有界并发，验证并发受控、不压垮生成/judge 模型服务
- [x] 6.3 实现部分失败统计（samples_total/executed/evaluated/failed）与「仅重跑失败样本」入口，验证 stats 计数与重跑正确

## 7. 人工复核

- [x] 7.1 实现复核队列生成（faithfulness 低于阈值 / 无答案作答 / 高风险，三选一命中即入队），验证触发规则
- [x] 7.2 实现 `eval_review` 评分 API（四维 0-2 分、一票否决、九类错误归因、多轮改判），验证一票否决优先于四维总分
- [x] 7.3 实现高价值样本回流数据集，验证回流样本 source 记录为复核回流

## 8. 统计与回归对比

- [x] 8.1 实现任务完成时聚合统计固化进 `eval_task.stats`（总体/按 question_type/按样本范围平均分、低分分布），验证各维度数值正确
- [x] 8.2 实现两任务回归对比（各指标 diff + 分数上升/下降样本清单），验证对比结果正确

## 9. 前端页面

- [x] 9.1 评测数据集管理页（含批量导入），验证页面可用（回灌入口前端暂缓，接口已具备）
- [x] 9.2 评测任务页（创建/进度/两阶段结果展示），验证状态流转展示正确
- [x] 9.3 人工复核工作台页（评分/一票否决/错误归因），验证交互与多轮复核
- [x] 9.4 统计与回归对比页，验证快照读取与对比展示
- [x] 9.5 路由与权限接入（业务专家角色可复核），验证权限守卫生效

## 10. 集成验证

- [x] 10.1 端到端跑通一个评测任务（数据集 → 阶段 1 执行 → 阶段 2 指标 → 人工复核 → 统计），验证离线闭环完整
