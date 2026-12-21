from pydantic import BaseModel
from datetime import date, datetime

class CallCenterResponse(BaseModel):
    result: bool
    status: str
    comment: str

class ManagerStatusResult(BaseModel):
    name: str
    shortnumber: int
    status: str
    ok: bool

class ActivationResponse(BaseModel):
    date: date
    results: list[ManagerStatusResult]
    not_in_schedule: list[str]

class ScheduleResponse(BaseModel):
    year: int
    month: int
    schedule: dict[str, list[str]]

class SyncProductsResponse(BaseModel):
    created: int
    updated: int
    unchanged: int
    lost: int

class DromPricelistsResponse(BaseModel):
    in_stock: int
    on_request: int

class PricelistsResponse(BaseModel):
    offers: int

class AvitoPricelistsResponse(BaseModel):
    offers: int
    to_fix: int

class BalanceResponse(BaseModel):
    platform: str
    amount: int
    daily_spend: int | None
    days_left: int | None
    status: str

class ProcessPhotosResponse(BaseModel):
    processed: int
    photos: int
    skipped: int
    errors: int
    sheets_written: bool = True

class PhotoSlotResponse(BaseModel):
    slot: int
    only_main: int
    only_site: int
    different: int
    wrong_case: int

class ComparePhotosResponse(BaseModel):
    synced: bool
    differences: int
    folders: list[PhotoSlotResponse]

class EpcPhotosResponse(BaseModel):
    created: int
    removed: int
    kept: int
    not_found: int
    pending: int
    waiting: int
    total: int
    errors: list[str]

class WeeklyPhotosResponse(BaseModel):
    week_start: date
    week_end: date
    total: int
    people: dict[str, int]
    sheets_written: bool

class FileCheckResponse(BaseModel):
    file: str
    modified: datetime | None
    fresh: bool
    error: str | None

class CheckPricelistsResponse(BaseModel):
    checked: int
    stale: int
    files: list[FileCheckResponse]
