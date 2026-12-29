from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import tempfile
from threading import RLock
from typing import Optional
import unicodedata


def _normalize_vi(text: str) -> str:
    """Chuyển chuỗi tiếng Việt có dấu thành chữ thường không dấu để tìm kiếm."""
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower().strip()

CATEGORIES = [
    ("Điện thoại", 18000000, ("Apple", "Samsung", "Xiaomi", "Oppo")),
    ("Laptop", 22000000, ("Apple", "Dell", "Asus", "Lenovo")),
    ("Tai nghe", 3500000, ("Sony", "Apple", "Samsung", "JBL")),
    ("Máy tính bảng", 12000000, ("Apple", "Samsung", "Xiaomi", "Lenovo")),
    ("Đồng hồ thông minh", 6500000, ("Apple", "Samsung", "Xiaomi", "Garmin")),
]

MODELS_BY_CATEGORY = {
    "Điện thoại": ["Pro Max", "Ultra", "Plus", "Note", "Lite"],
    "Laptop": ["Air", "Pro", "Zen", "Think", "Slim"],
    "Tai nghe": ["WH-1000", "Buds Pro", "Studio", "Live", "Bass"],
    "Máy tính bảng": ["Pad Pro", "Tab S", "Pad Air", "MatePad", "Tab Lite"],
    "Đồng hồ thông minh": ["Watch Ultra", "Watch S", "Band Pro", "Forerunner", "Active"],
}

VARIANTS_BY_CATEGORY = {
    "Điện thoại": ("128GB", "256GB"),
    "Laptop": ("16GB/512GB", "32GB/1TB"),
    "Tai nghe": ("Bản Tiêu chuẩn", "Bản Chống ồn ANC"),
    "Máy tính bảng": ("WiFi 128GB", "5G 256GB"),
    "Đồng hồ thông minh": ("41mm", "45mm"),
}

STORES = ("TechZone", "MegaMart", "DigiStore", "SmartBuy", "VNShop")


@dataclass
class MockProduct:
    id: int
    name: str
    category: str
    brand: str
    model: str
    variant: str
    platform: str
    original_price: float
    current_price: float
    image_url: str
    url: str
    updated_at: str
    is_discounted: bool = False
    sale_quantity: Optional[int] = None
    sale_sold: int = 0
    sale_start_at: Optional[str] = None
    sale_end_at: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class MockCatalog:
    """Kho 1.000 sản phẩm giả lập (5 danh mục x 4 hãng x 5 mẫu x 2 cấu hình x 5 cửa hàng)."""

    def __init__(self, base_url: str = "http://127.0.0.1:5001", state_file: Optional[Path] = None):
        self.base_url = base_url.rstrip("/")
        self._lock = RLock()
        self.products: dict[int, MockProduct] = {}
        raw_pg = (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or "").strip()
        if raw_pg.startswith("postgres://"):
            raw_pg = raw_pg.replace("postgres://", "postgresql://", 1)
        self._pg_dsn: Optional[str] = raw_pg if raw_pg.startswith("postgresql://") else None
        self._pg_ready = False
        self._recent_restored: dict[int, str] = {}
        if state_file is not None:
            self._state_file: Optional[Path] = Path(state_file)
        elif os.getenv("VERCEL") and not self._pg_dsn:
            self._state_file = Path(tempfile.gettempdir()) / "mock_store_sales.json"
        else:
            self._state_file = None
        self._generate_catalog()
        self._load_state()

    def _has_shared_store(self) -> bool:
        return bool(self._pg_dsn or self._state_file)

    def _ensure_pg_table(self, cur) -> None:
        if self._pg_ready:
            return
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS mock_store_state (
                id INTEGER PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._pg_ready = True

    def _read_raw_state(self) -> Optional[dict]:
        """Đọc snapshot trạng thái sale từ Neon Postgres hoặc tệp JSON."""
        if self._pg_dsn:
            try:
                import psycopg2
            except ImportError:
                return None
            conn = None
            try:
                conn = psycopg2.connect(self._pg_dsn, connect_timeout=5)
                with conn:
                    with conn.cursor() as cur:
                        self._ensure_pg_table(cur)
                        cur.execute("SELECT payload FROM mock_store_state WHERE id = 1")
                        row = cur.fetchone()
                if not row:
                    return {}
                raw = json.loads(row[0])
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return None
            finally:
                if conn is not None:
                    conn.close()

        if self._state_file:
            if not self._state_file.exists():
                return {}
            try:
                raw = json.loads(self._state_file.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
            except (OSError, ValueError):
                return None
        return None

    def _write_raw_state(self, payload: dict) -> None:
        """Ghi snapshot trạng thái sale lên Neon Postgres hoặc tệp JSON."""
        now_iso = datetime.now(timezone.utc).isoformat()
        serialized = json.dumps(payload)
        if self._pg_dsn:
            try:
                import psycopg2
            except ImportError:
                return
            conn = None
            try:
                conn = psycopg2.connect(self._pg_dsn, connect_timeout=5)
                with conn:
                    with conn.cursor() as cur:
                        self._ensure_pg_table(cur)
                        cur.execute(
                            """
                            INSERT INTO mock_store_state (id, payload, updated_at)
                            VALUES (1, %s, %s)
                            ON CONFLICT (id) DO UPDATE
                            SET payload = EXCLUDED.payload, updated_at = EXCLUDED.updated_at
                            """,
                            (serialized, now_iso),
                        )
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
            return

        if self._state_file:
            try:
                self._state_file.parent.mkdir(parents=True, exist_ok=True)
                self._state_file.write_text(serialized, encoding="utf-8")
            except OSError:
                pass

    def _load_state(self) -> None:
        """Đồng bộ snapshot sản phẩm đang sale (và vừa khôi phục) từ bộ nhớ chung."""
        if not self._has_shared_store():
            return
        with self._lock:
            raw = self._read_raw_state()
            if raw is None:
                return
            active_ids: set[int] = set()
            new_restored: dict[int, str] = {}
            for pid_str, patch in raw.items():
                try:
                    pid = int(pid_str)
                except (TypeError, ValueError):
                    continue
                p = self.products.get(pid)
                if not p or not isinstance(patch, dict):
                    continue
                for key in (
                    "current_price",
                    "is_discounted",
                    "sale_quantity",
                    "sale_sold",
                    "sale_start_at",
                    "sale_end_at",
                    "updated_at",
                ):
                    if key in patch:
                        setattr(p, key, patch[key])
                active_ids.add(pid)
                if not p.is_discounted:
                    new_restored[pid] = p.updated_at

            # Đặt lại các SP đã bị worker khác khôi phục/gỡ khỏi snapshot
            for pid, p in self.products.items():
                if pid in active_ids:
                    continue
                if (
                    p.is_discounted
                    or p.current_price != p.original_price
                    or p.sale_quantity is not None
                    or p.sale_end_at is not None
                ):
                    p.current_price = p.original_price
                    p.is_discounted = False
                    p.sale_quantity = None
                    p.sale_sold = 0
                    p.sale_start_at = None
                    p.sale_end_at = None
            self._recent_restored = new_restored

    def _save_state(self) -> None:
        """Lưu trạng thái các SP đang sale và vừa khôi phục trong 10 phút gần nhất."""
        if not self._has_shared_store():
            return
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        self._recent_restored = {
            pid: ts
            for pid, ts in self._recent_restored.items()
            if (dt := self._parse_iso(ts)) is not None and dt >= cutoff
        }
        payload = {}
        for pid, p in self.products.items():
            if p.is_discounted or p.current_price != p.original_price or pid in self._recent_restored:
                payload[str(pid)] = {
                    "current_price": p.current_price,
                    "is_discounted": p.is_discounted,
                    "sale_quantity": p.sale_quantity,
                    "sale_sold": p.sale_sold,
                    "sale_start_at": p.sale_start_at,
                    "sale_end_at": p.sale_end_at,
                    "updated_at": p.updated_at,
                }
        self._write_raw_state(payload)

    def _generate_catalog(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        pid = 1
        for cat_idx, (category, base_price, brands) in enumerate(CATEGORIES):
            models = MODELS_BY_CATEGORY[category]
            variants = VARIANTS_BY_CATEGORY[category]
            for brand_idx, brand in enumerate(brands):
                for model_idx, model in enumerate(models):
                    for var_idx, variant in enumerate(variants):
                        for store_idx, store in enumerate(STORES):
                            # Tạo giá khác nhau nhẹ giữa cấu hình và giữa 5 cửa hàng
                            price = (
                                base_price
                                + brand_idx * 1200000
                                + model_idx * 800000
                                + var_idx * 2500000
                                + (store_idx - 2) * 350000
                            )
                            price = float(max(500000, round(price, -3)))
                            name = f"{brand} {model} {variant} ({category})"
                            self.products[pid] = MockProduct(
                                id=pid,
                                name=name,
                                category=category,
                                brand=brand,
                                model=model,
                                variant=variant,
                                platform=store,
                                original_price=price,
                                current_price=price,
                                image_url=f"{self.base_url}/svg/{pid}.svg",
                                url=f"{self.base_url}/product/{pid}",
                                updated_at=now_iso,
                                is_discounted=False,
                            )
                            pid += 1

    @staticmethod
    def _parse_iso(iso_str: Optional[str]) -> Optional[datetime]:
        if not iso_str:
            return None
        try:
            dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def _expire_if_ended(self, p: MockProduct, now: datetime) -> bool:
        """Tự khôi phục giá gốc nếu đợt sale đã hết hạn hoặc hết suất."""
        if not p.is_discounted:
            return False
        end_dt = self._parse_iso(p.sale_end_at)
        time_over = end_dt is not None and now >= end_dt
        sold_out = p.sale_quantity is not None and p.sale_sold >= p.sale_quantity
        if not (time_over or sold_out):
            return False
        with self._lock:
            if not p.is_discounted:
                return False
            p.current_price = p.original_price
            p.is_discounted = False
            p.sale_quantity = None
            p.sale_sold = 0
            p.sale_start_at = None
            p.sale_end_at = None
            p.updated_at = now.isoformat()
            self._recent_restored[p.id] = p.updated_at
            self._save_state()
            return True

    def list_products(
        self,
        q: str = "",
        category: str = "",
        platform: str = "",
        page: int = 1,
        per_page: int = 24,
        only_discounted: bool = False,
    ) -> tuple[list[MockProduct], int]:
        self._load_state()
        now = datetime.now(timezone.utc)
        q_lower = (q or "").strip().lower()
        items = list(self.products.values())
        for p in items:
            if p.is_discounted:
                self._expire_if_ended(p, now)
        if only_discounted:
            items = [p for p in items if p.is_discounted]
        if category:
            items = [p for p in items if p.category == category]
        if platform:
            items = [p for p in items if p.platform == platform]
        if q_lower:
            norm_q = _normalize_vi(q_lower)
            items = [
                p
                for p in items
                if norm_q in _normalize_vi(f"{p.name} {p.brand} {p.category}")
            ]
        total = len(items)
        start = max(0, (page - 1) * per_page)
        return items[start : start + per_page], total

    def get(self, product_id: int) -> Optional[MockProduct]:
        self._load_state()
        p = self.products.get(product_id)
        if p and p.is_discounted:
            self._expire_if_ended(p, datetime.now(timezone.utc))
        return p

    def apply_discount(
        self,
        product_id: int,
        discount_percent: Optional[float] = None,
        new_price: Optional[float] = None,
        sale_quantity: Optional[int] = None,
        duration_minutes: Optional[int] = None,
    ) -> Optional[MockProduct]:
        with self._lock:
            self._load_state()
            p = self.products.get(product_id)
            if not p:
                return None
            if new_price is not None and new_price > 0:
                p.current_price = float(round(new_price, -3))
            else:
                pct = discount_percent if discount_percent and 0 < discount_percent < 100 else 20.0
                p.current_price = float(round(p.original_price * (1 - pct / 100.0), -3))
            now = datetime.now(timezone.utc)
            p.is_discounted = p.current_price < p.original_price
            if p.is_discounted:
                qty = int(sale_quantity) if sale_quantity and int(sale_quantity) > 0 else 20
                dur = int(duration_minutes) if duration_minutes and int(duration_minutes) > 0 else 30
                p.sale_quantity = qty
                p.sale_sold = 0
                p.sale_start_at = now.isoformat()
                p.sale_end_at = (now + timedelta(minutes=dur)).isoformat()
                self._recent_restored.pop(p.id, None)
            else:
                p.sale_quantity = None
                p.sale_sold = 0
                p.sale_start_at = None
                p.sale_end_at = None
            p.updated_at = now.isoformat()
            if not p.is_discounted:
                self._recent_restored[p.id] = p.updated_at
            self._save_state()
            return p

    def record_sale_purchase(self, product_id: int, qty: int = 1) -> Optional[MockProduct]:
        """Ghi nhận thêm lượt mua trong đợt sale; tự kết thúc sale khi hết suất."""
        now = datetime.now(timezone.utc)
        with self._lock:
            self._load_state()
            p = self.products.get(product_id)
            if not p or not p.is_discounted:
                return p
            if p.sale_quantity is not None:
                p.sale_sold = min(p.sale_quantity, p.sale_sold + max(1, int(qty)))
                if p.sale_sold >= p.sale_quantity:
                    p.current_price = p.original_price
                    p.is_discounted = False
                    p.sale_quantity = None
                    p.sale_sold = 0
                    p.sale_start_at = None
                    p.sale_end_at = None
            p.updated_at = now.isoformat()
            if not p.is_discounted:
                self._recent_restored[p.id] = p.updated_at
            self._save_state()
            return p

    def restore_price(self, product_id: int) -> Optional[MockProduct]:
        with self._lock:
            self._load_state()
            p = self.products.get(product_id)
            if not p:
                return None
            p.current_price = p.original_price
            p.is_discounted = False
            p.sale_quantity = None
            p.sale_sold = 0
            p.sale_start_at = None
            p.sale_end_at = None
            p.updated_at = datetime.now(timezone.utc).isoformat()
            self._recent_restored[p.id] = p.updated_at
            self._save_state()
            return p

    def count_discounted(self, reload: bool = True) -> int:
        if reload:
            self._load_state()
        now = datetime.now(timezone.utc)
        count = 0
        for p in self.products.values():
            if p.is_discounted and not self._expire_if_ended(p, now):
                count += 1
        return count

    def apply_random_flash_sale(
        self,
        count: int = 10,
        min_percent: int = 10,
        max_percent: int = 35,
        min_qty: int = 5,
        max_qty: int = 30,
        duration_minutes: int = 30,
    ) -> list[MockProduct]:
        """Chọn ngẫu nhiên nhiều sản phẩm và bật Flash Sale kèm SL & thời gian ngẫu nhiên."""
        now = datetime.now(timezone.utc)
        end_iso = (now + timedelta(minutes=max(1, int(duration_minutes)))).isoformat()
        start_iso = now.isoformat()
        with self._lock:
            self._load_state()
            pool_not_sale = [p for p in self.products.values() if not p.is_discounted]
            target_n = max(1, min(len(self.products), int(count)))
            if len(pool_not_sale) >= target_n:
                chosen = random.sample(pool_not_sale, target_n)
            else:
                chosen = list(pool_not_sale)
                remaining_pool = [p for p in self.products.values() if p.is_discounted]
                need = target_n - len(chosen)
                if remaining_pool and need > 0:
                    chosen.extend(random.sample(remaining_pool, min(need, len(remaining_pool))))

            lo_pct = max(5, min(80, int(min_percent)))
            hi_pct = max(lo_pct, min(90, int(max_percent)))
            lo_qty = max(1, int(min_qty))
            hi_qty = max(lo_qty, int(max_qty))

            for p in chosen:
                pct = random.randint(lo_pct, hi_pct)
                p.current_price = float(round(p.original_price * (1 - pct / 100.0), -3))
                p.is_discounted = p.current_price < p.original_price
                p.sale_quantity = random.randint(lo_qty, hi_qty)
                p.sale_sold = 0
                p.sale_start_at = start_iso
                p.sale_end_at = end_iso
                p.updated_at = start_iso
                if p.is_discounted:
                    self._recent_restored.pop(p.id, None)
            self._save_state()
            return chosen

    def restore_all_discounts(self) -> int:
        """Khôi phục giá gốc cho toàn bộ sản phẩm đang sale."""
        now_iso = datetime.now(timezone.utc).isoformat()
        restored = 0
        with self._lock:
            self._load_state()
            for p in self.products.values():
                if p.is_discounted or p.sale_quantity is not None or p.sale_end_at is not None:
                    p.current_price = p.original_price
                    p.is_discounted = False
                    p.sale_quantity = None
                    p.sale_sold = 0
                    p.sale_start_at = None
                    p.sale_end_at = None
                    p.updated_at = now_iso
                    self._recent_restored[p.id] = now_iso
                    restored += 1
            self._save_state()
        return restored

    def get_changes(self, since_iso: Optional[str] = None) -> list[MockProduct]:
        self._load_state()
        now = datetime.now(timezone.utc)
        for p in self.products.values():
            if p.is_discounted:
                self._expire_if_ended(p, now)
        if not since_iso:
            return [p for p in self.products.values() if p.is_discounted or p.id in self._recent_restored]
        return [p for p in self.products.values() if p.updated_at > since_iso]
