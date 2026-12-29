"""预留接口：发布适配器（今天不实现，前期人工发布）。

输入：成品包（products/<编号>/manifest.json 的 platform_map）+ 账号 id。
输出：发布回执 {platform, account_id, post_url, published_at}，写回 manifest.publish.posts。
将来可接：平台原生 API / Metricool 等排期工具。
"""
from __future__ import annotations


class Publisher:
    name = "manual"

    def publish(self, product_dir, account_id: str, platform: str) -> dict:
        raise NotImplementedError("发布适配器是预留接口；前期由人工在原生 App 发布")
