"""预留接口：飞书 Base 读写（今天不实现）。

飞书 Base 只是看板，不是引擎主体。将来只做两件事：
1. 读「多账号配置表 / 账号总账」当账号配置来源（替代或补充 config/accounts.yaml）；
2. 把结果回写成一行：巡检单选「24至48h可见性巡检」、产能需求账的状态与成品链接。

字段映射（实号总账 tblfbuqSh1ufOyqK）：
  账号编号→id  所属项目→line  平台→platform  账号名或Handle→handle  主页链接→profile_url
  首帖链接→check_urls[0]  状态→status  登录设备→device  签发人→owner
  24至48h可见性巡检 ← patrol mark 的人工结论（正常可见 / 限流异常 / 封禁 / 未核验）
调用方式：lark-cli base +record-list / +record-batch-update --as user（只写目标单元格，写后回读）。
"""
from __future__ import annotations


class FeishuBaseAccounts:
    def __init__(self, base_token: str, table_id: str):
        self.base_token = base_token
        self.table_id = table_id

    def load(self) -> list[dict]:
        raise NotImplementedError("feishu_base 读账号是预留接口；今天账号来自 config/accounts.yaml")

    def write_visibility(self, account_id: str, result: str) -> None:
        raise NotImplementedError("feishu_base 回写巡检单选是预留接口")
