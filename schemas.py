from typing import List, Optional
from pydantic import BaseModel, Field


class SearchPlan(BaseModel):
    """Structured output parsed from the user's natural-language query."""
    location: str = Field(..., description="Target town, city, or lat,lng coordinates")
    categories: List[str] = Field(..., min_length=1, description="List of business categories to scrape")
    radius_km: float = Field(default=8.0, ge=1.0, le=50.0, description="Search radius in kilometres from town centre")


class BusinessRecord(BaseModel):
    """Validated, standardized business listing."""
    business_name: str
    category: str
    google_category: Optional[str] = None
    rating: Optional[float] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    distance_km: Optional[float] = None
    maps_url: Optional[str] = None