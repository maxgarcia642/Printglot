"""What flows through the pipeline: pages of pixels, and the choices for a job."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from .media import Media

Image.MAX_IMAGE_PIXELS = 600_000_000    # an A3 page at 1200 dpi is about 280 million


@dataclass
class Page:
    """One side of one sheet, already at the printer's resolution.

    image is "1" (0 = black), "L" (0 = black) or "RGB".
    """
    image: Image.Image
    dpi_x: int
    dpi_y: int
    media: Media
    number: int = 1
    total: Optional[int] = None
    back: bool = False

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height


ONE_SIDED = "one-sided"
LONG_EDGE = "two-sided-long-edge"
SHORT_EDGE = "two-sided-short-edge"


@dataclass
class JobOptions:
    """Everything the person asked for, in IPP vocabulary."""
    title: str = "Untitled"
    user: str = "anonymous"
    copies: int = 1
    sides: str = ONE_SIDED
    media: Optional[str] = None
    color: str = "auto"                 # auto | color | monochrome
    quality: int = 4                    # 3 draft, 4 normal, 5 high
    scaling: str = "auto"               # auto | fit | fill | none
    orientation: int = 3                # 3 portrait, 4 landscape, 5 rev. landscape, 6 rev. portrait
    page_ranges: List[Tuple[int, int]] = field(default_factory=list)
    media_type: str = "stationery"
    media_source: str = "auto"
    collate: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)

    def wants_page(self, number: int) -> bool:
        return not self.page_ranges or any(a <= number <= b for a, b in self.page_ranges)

    @property
    def duplex(self) -> bool:
        return self.sides != ONE_SIDED
