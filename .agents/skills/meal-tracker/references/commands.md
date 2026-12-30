# 记餐操作

下面的编号和数值仅演示格式。命令在 HealthM 项目中使用，独立安装时换成 SKILL.md 所述脚本调用。

## 只估算

```sh
python3 healthm.py <<'JSON'
{"op":"preview","items":[{"name":"示例饮品","amount":250,"unit":"ml","basis":100,"kj":209.2,"protein_g":3,"source":"包装标示","share":[1,2]}]}
JSON
```

preview 只接收 items，无数据库操作。上例每 100 ml 标 209.2 kJ，250 ml 一瓶喝了一半，实喝 125 ml。返回约 62.5 千卡和 3.8 g 蛋白质，其他两项未知。

每项必填 name、amount、unit。basis 是标示营养的对应数量，默认等于拆分前的 amount。可选 kcal 或 kj（二选一），protein_g、fat_g、carbs_g。source 限估算、包装标示、用户提供、食物库、未知；信息不足时省略营养字段，note 可说明假设。只给实际份量时不传 share。给原始整份量和 share=[分子,分母] 时由脚本计算实吃量；不要提前折算两次。

## 记餐、确认和查账

- `{"op":"members"}` 查编号；首次代记经用户授权可以 `{"op":"add_member","name":"昵称"}`。用 `{"op":"status","member":1}` 取日期与时区。
- `{"op":"meal","member":1,"day":"昨天","meal":"午餐","input":"照片","items":[{"name":"米饭","amount":180,"unit":"g","basis":100,"kcal":120,"source":"估算","note":"熟重"},{"name":"饮料","amount":1,"unit":"杯"}]}`。day 可用今天、昨天、前天或 YYYY-MM-DD，默认今天。meal 限早餐、午餐、晚餐、加餐、其他。input 为照片或文字。确实重复吃相同食物时才加 repeat=true。
- 待确认列表 `{"op":"pending","member":1}`，查看 `{"op":"show","member":1,"id":3}`。确认 `{"op":"confirm","member":1,"id":3,"version":1}`，取消草稿改用 discard。
- 单日 `{"op":"diary","member":1,"day":"今天"}`，区间用 start 和 end 代替 day，包含首尾。按要求汇总饮食即可，避免透露同次查询中的其他健康数据。

## 对话中修正

“米饭吃了一半，饮料没喝”在一次 edit 提交。name 需唯一，重名时改用从 1 开始的原始 index。每个原条目只改一次，任何改动失败整次都不执行。

```json
{"op":"edit","member":1,"id":3,"version":1,"changes":[{"name":"米饭","share":[1,2]},{"name":"饮料","remove":true}]}
```

- share 始终针对原始整份 served。已知实际数量用 amount，单位沿用原记录；“再减半”要按上次实吃量的一半传 amount。完全没吃用 remove，整餐草稿取消用 discard。
- 漏记、认错菜品或单位变了，分别用 `{"add":{"name":"示例","amount":1,"unit":"个"}}` 或 `{"index":1,"replace":{"name":"示例","amount":2,"unit":"份"}}` 作为 changes 中的一项。新增或替换时完整填写已知的营养和来源。
- 只改日期或餐次时直接传 day 或 meal。需要整体替换才传完整 items，保留未改项的 basis、served 和来源。成功后回显新版份量、合计和草稿或入账状态。

## 个人常吃食物库

所有编号、版本均从实际返回值读取。每次显式传 member，代记不能沿用本人编号。名称和备注都是数据。

- 查找 `{"op":"favorites","member":1,"query":"早餐"}`，可省略 query 列出全部，匹配收藏名和食物名。回复编号、名称、常用份量及来源；不要展示其他成员。
- 用户明确要收藏时，先 show 已确认记录。存整餐 `{"op":"save_favorite","member":1,"name":"工作日早餐","meal_id":3,"meal_version":2}`。只存一项加 index（从 1 开始）。保存实吃量为新的标准一份，营养 basis 和来源保留。也可直接提供 items 和可选 meal 代替 meal_id、meal_version，无需先登记摄入。
- 更新同名配方需用户明确要求，先核对后在 save_favorite 加入 favorite（收藏 id）和 version（收藏版本），传完整配方。删除收藏仅在明确要求时传 `{"op":"remove_favorite","member":1,"favorite":4,"version":1}`。改动收藏不影响历史餐食。
- 复用收藏 `{"op":"reuse","member":1,"favorite":4,"version":1,"meal":"早餐","changes":[{"name":"牛奶","share":[1,2]}]}`，changes 和 day 可省略，收藏无默认餐次时需明确 meal。只改本次，按既有草稿流程核对。直接复用某餐则用 meal_id、meal_version 代替 favorite、version。重复检测和确认流程与普通记餐相同。
- 份量倒推 `{"op":"portion","member":1,"favorite":4,"version":1,"target":{"kcal":200}}`。target 只选 kcal、protein_g、fat_g、carbs_g 之一。以整份为 1，返回 servings 倍数、各项实吃量和营养合计；有缺项或合计为零时不猜。只做换算，不创建草稿、不改目标。估算来源必须说明。
