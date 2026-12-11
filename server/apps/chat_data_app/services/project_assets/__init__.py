"""数据源组资产物化（语义模型 → 项目文件）。"""

from .asset_renderer import ChatDataProjectAssets, render_semantic_assets

__all__ = ["ChatDataProjectAssets", "render_semantic_assets"]
