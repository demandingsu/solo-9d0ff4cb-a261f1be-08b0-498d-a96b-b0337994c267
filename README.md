# StudioGuard · 录音棚串音隔离演练页

录音棚里，话筒的声音串进了不该听到它的耳返。这个 Flask 页面用来做隔离演练：
录入最多 12 条已开的有向送声线路，标出不能关的线路，给每副耳机填上必听和
禁听的话筒，页面给出**关线最少**的方案，切断串音并保住所有必听话筒；排不出
方案就直接提示。调音师可以试关一条线，或修改某副耳机的必听/禁听名单——
**改后仍能完成隔离才受理**，并按剩余线路重算；否则保留原接法和原名单。

## 启动（Docker Compose）

```bash
docker compose up --build
# 打开 http://localhost:8000
```

健康检查：`GET /healthz`。容器以非 root 用户运行，根文件系统只读（`/tmp`
为 tmpfs），并设置 `no-new-privileges`。

## 数据模型

```jsonc
{
  "lines": [                       // 已开的有向送声线路，最多 12 条
    {"id": "L1", "source": "Vocal", "targets": ["Singer"], "locked": true}
    // 一条线可同时送往多副耳机（共享送声）："targets": ["Drummer", "Bassist"]
    // locked=true 即“不能关”，方案绝不会切断它
  ],
  "headphones": [                  // 每副耳机的必听 / 禁听名单
    {"id": "Singer", "must": ["Vocal", "Kick"], "forbid": ["GTR", "Click"]}
  ]
}
```

* 必听：该话筒必须还能通过至少一条未关的线路送达这副耳机。
* 禁听：任何未关线路都不能把该话筒送进这副耳机。
* 同一条共享送声线可以“对 A 是必听、对 B 是禁听”，求解会权衡。
* 已关线路（`closed: true`）保留在页面历史中，不计入方案，可随时恢复。

## 求解方法（`engine.py`）

只有“话筒在该耳机禁听名单里”的线路才可能造成串音，因此只在这些候选线上
做搜索；其它线切断只会伤害必听规则。按切断条数 1、2、3… 枚举候选线组合
（≤12 条线，至多 4096 个子集），第一个通过全部规则校验的组合就是精确的
最少关线方案。锁定线路不进入候选；若锁定线路本身就在泄漏，判定为无法隔离
并说明原因。无法隔离时给出具体证据（例如“再没有线路能送必听话筒 X”，或
“线路 L3 不能关但 GTR 在 Singer 的禁听名单里”）。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 演练页面 |
| GET | `/api/meta` | 线路条数上限 |
| GET | `/api/sample` | 内置示例接法 |
| POST | `/api/solve` | 校验接法并返回最少关线方案 + 每副耳机核对表 |
| POST | `/api/trial-close` | 试关一条线；改后无法隔离返回 409 并原样返回旧接法 |
| POST | `/api/update-rules` | 修改某耳机名单；改后无法隔离返回 409 并原样返回旧名单 |

`/api/solve` 的返回含 `state`（服务端认可的接法，前端以此为准回滚）、
`solution`（`feasible/cut/remaining/reason/failures`）、`plan`（可读的关线
清单）和 `verification`（每副耳机的必听/收到/禁听/结论）。

## 测试

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

`tests/test_engine.py` 覆盖最少关线最优性（含独立暴力对照）、锁定线、共享
送声、无解取证、12 条上限与校验；`tests/test_api.py` 覆盖试关/改名单的
受理与退回（状态、方案、名单均保持原样）以及非法输入。

## 实现说明与余项

见交付说明中的“实现、实测结果、余项”。
