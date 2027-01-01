# 每日提醒与恢复

HealthM 提供称重、服药两条提醒模板。ChatGPT 定时任务负责发送通知。下载项目、运行预览、切换 Git 版本都不会自动创建或更改云端任务。收到提醒后，称重结果仍需本人提供，系统不会推断已经服药。

## 设置与核对

1. 在 ChatGPT 中指定每天的时间和时区，例如「每天早上八点半提醒我称重」和「按我的用药计划，每晚九点提醒我吃药」。示例时间仅供演示。
2. 先查看是否已有同名任务。已有任务就修改原任务，遇到重名先核对。分别检查两条任务的时区、重复频率、启用状态和下次执行时间。
3. 想保存版本时，按已核实的设置填写个人配置。每条提醒只保存 24 小时制的时间、IANA 时区和开关。无需记录任务编号、药名、剂量或健康数据。

从项目根目录运行以下命令可预览模拟计划。输出中的重复规则不含历史首次执行日期，便于在恢复时从下一个时间点开始。

```sh
python3 reminders.py reminders.example.json
```

## 保存个人设置

将个人配置放在主仓库忽略的 `data/reminders/settings.json`。可参照 [JSON 示例](../reminders.example.json) 填写。运行 `python3 reminders.py` 校验个人配置，缺少文件时程序会报错，不会改用示例。

如需独立版本管理，在这个目录单独初始化 Git，保持没有远端。以下命令只在首次建库时使用，提交前请先核对内容。

```sh
git init -b main data/reminders
git -C data/reminders config push.default nothing
git -C data/reminders add -- settings.json
git -C data/reminders commit -m "保存已核对的提醒配置"
git -C data/reminders tag -a v0.7.0 -m "首次保存提醒设置"
```

之后每次变更都先核实云端结果，再更新个人配置文件，向本地仓库提交新版本。保留旧标签。个人仓库只存在本机，需要换机时单独备份整个目录。

## 恢复时先预览

在项目根目录查看历史配置。下面的操作不会覆盖文件，也不会发送提醒。

```sh
git -C data/reminders log --oneline --decorate
git -C data/reminders show v0.7.0:settings.json | python3 reminders.py -
```

- **只恢复提醒时间**时，以预览结果为准，按标题找到 ChatGPT 中对应任务，更新原任务的时间、时区和开关。核实下次执行时间后，将恢复的设置作为本地新提交保存。
- **恢复提醒文案**时，使用对应公开版本的 `reminders.py` 预览。若同名任务已不存在，核对后再决定是否重建。
- **回到 v0.6.0 的无提醒状态**时，在 ChatGPT 中暂停这两条任务，保留历史。仅切换代码版本不会停止通知。
- **撤销公开代码更新**时，在干净分支上用 `git revert` 撤销目标提交并运行测试，保留原发布标签。无需还原健康数据库。
