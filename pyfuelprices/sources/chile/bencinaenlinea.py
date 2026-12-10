"""Bencina en Linea (CNE / SEC) data source.

Bencina en Linea is the official fuel price site of the Chilean
Comision Nacional de Energia. Its public API returns every station
in the country in one response, so the dataset is downloaded once
and filtered locally for each configured area.

Fuel types use the short codes published by the API:

- 93, 95, 97: gasoline by octane rating
- DI: diesel
- KE: kerosene
- GLP, GNC: vehicle LPG and CNG (priced per m3, not per litre)

Plain codes are self service prices ("AutoServicio"). Stations that
also offer attended service ("Asistido") publish that price under an
"A" prefix (A93, A95, A97, ADI, AKE). The service type of every price
is exposed in the fuel props.
"""

import asyncio
import logging
from datetime import datetime, timedelta

import aiohttp
from geopy import distance

from pyfuelprices.const import (
    PROP_FUEL_LOCATION_SOURCE,
    PROP_FUEL_LOCATION_PREVENT_CACHE_CLEANUP,
    PROP_FUEL_LOCATION_SOURCE_ID,
    PROP_AREA_LAT,
    PROP_AREA_LONG,
    PROP_AREA_RADIUS
)
from pyfuelprices.sources import Source, UpdateFailedError
from pyfuelprices.fuel import Fuel
from pyfuelprices.fuel_locations import FuelLocation
from pyfuelprices._version import __version__ as VERSION

from .const import (
    CL_BENCINAENLINEA_ID,
    CL_BENCINAENLINEA_STATIONS,
    CL_BENCINAENLINEA_BRANDS,
    CL_BENCINAENLINEA_TIMEOUT,
    CL_BENCINAENLINEA_DATASET_TTL_MINUTES,
    CL_BENCINAENLINEA_PRICE_DATE_FORMAT
)

_LOGGER = logging.getLogger(__name__)

MILES_PER_LAT_DEGREE = 69.0


class BencinaEnLineaSource(Source):
    """Bencina en Linea fuel source."""

    country_code = "CL"

    update_interval = timedelta(hours=6)
    provider_name = CL_BENCINAENLINEA_ID
    location_cache: dict[str, FuelLocation] = {}
    _url: str = CL_BENCINAENLINEA_STATIONS
    _headers = {
        "User-Agent": f"pyfuelprices-{VERSION}",
        "Accept": "application/json"
    }
    _timeout = CL_BENCINAENLINEA_TIMEOUT

    def __init__(self, *args, **kwargs) -> None:
        """Start a new instance of the source."""
        super().__init__(*args, **kwargs)
        self._stations: list[dict] | None = None
        self._brands: dict[int, str] = {}
        self._dataset_expires: datetime = datetime.now()
        self._dataset_lock = asyncio.Lock()

    async def _send_request(self, url: str) -> dict:
        """Send a request to the API and return the decoded JSON body."""
        _LOGGER.debug("Sending HTTP request to %s with URL %s", self.provider_name, url)
        async with self._client_session.get(
            url=url,
            headers=self._headers,
            timeout=aiohttp.ClientTimeout(total=self._timeout)
        ) as response:
            if response.ok:
                return await response.json(content_type=None)
            raise UpdateFailedError(
                status=response.status,
                response=await response.text(),
                headers=response.headers,
                service=self.provider_name
            )

    async def _get_stations(self) -> list[dict]:
        """Return the national station list, downloading it when stale."""
        async with self._dataset_lock:
            if self._stations is not None and self._dataset_expires > datetime.now():
                return self._stations
            stations = (await self._send_request(self._url)).get("data") or []
            try:
                brands = (await self._send_request(CL_BENCINAENLINEA_BRANDS)).get("data") or []
                self._brands = {b["id"]: str(b["nombre"]).strip() for b in brands}
            except (UpdateFailedError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                # brand names are cosmetic, keep any previous mapping.
                _LOGGER.warning("Unable to refresh %s brands: %r", self.provider_name, exc)
            self._stations = stations
            self._dataset_expires = datetime.now() + timedelta(
                minutes=CL_BENCINAENLINEA_DATASET_TTL_MINUTES
            )
            _LOGGER.debug("Downloaded %s stations from %s", len(stations), self.provider_name)
            return self._stations

    @staticmethod
    def _coordinates(station: dict) -> tuple[float, float] | None:
        """Return the station coordinates, None when they are unusable."""
        try:
            lat = float(station["latitud"])
            long = float(station["longitud"])
        except (KeyError, TypeError, ValueError):
            return None
        if not (-90 <= lat <= 90 and -180 <= long <= 180):
            return None
        return (lat, long)

    def _stations_in_area(self, stations: list[dict], area: dict) -> list[dict]:
        """Filter the national list down to a single area (radius in miles)."""
        centre = (area[PROP_AREA_LAT], area[PROP_AREA_LONG])
        radius = area[PROP_AREA_RADIUS]
        lat_margin = radius / MILES_PER_LAT_DEGREE
        matches = []
        for station in stations:
            coords = self._coordinates(station)
            if coords is None:
                continue
            # cheap latitude pre-filter before the geodesic distance.
            if abs(coords[0] - centre[0]) > lat_margin:
                continue
            if distance.distance(centre, coords).miles <= radius:
                matches.append(station)
        return matches

    async def search_sites(self, coordinates, radius: float) -> list[dict]:
        """Return all available sites within a given radius."""
        # first query the API to populate cache / update data in case this data is unavailable.
        data = await super().search_sites(coordinates, radius)
        if len(data) > 0:
            return data
        await self.update(
            areas=[{
                PROP_AREA_LAT: coordinates[0],
                PROP_AREA_LONG: coordinates[1],
                PROP_AREA_RADIUS: radius
            }],
            force=True
        )
        return await super().search_sites(coordinates, radius)

    async def update_area(self, area: dict) -> bool:
        """Update a given area."""
        stations = self._stations_in_area(await self._get_stations(), area)
        if len(stations) == 0:
            _LOGGER.debug("No %s stations in area %s.", self.provider_name, area)
            return False
        await self.parse_response(stations)
        return True

    async def parse_response(self, response) -> list[FuelLocation]:
        """Converts Bencina en Linea data into fuel price mapping."""
        for location_raw in response:
            coords = self._coordinates(location_raw)
            fuels = self.parse_fuels(location_raw.get("combustibles") or [])
            if coords is None or len(fuels) == 0:
                continue
            site_id = f"{self.provider_name}_{location_raw['id']}"
            _LOGGER.debug("Parsing location %s", site_id)
            brand = self._brands.get(location_raw.get("marca"), "")
            street = str(location_raw.get("direccion") or "").strip()
            address = ", ".join(
                part for part in (
                    street,
                    str(location_raw.get("comuna") or "").strip(),
                    str(location_raw.get("region") or "").strip()
                ) if part
            )
            location = FuelLocation.create(
                site_id=site_id,
                name=f"{brand} {street}".strip(),
                address=address,
                brand=brand,
                lat=coords[0],
                long=coords[1],
                available_fuels=fuels,
                postal_code=None,
                currency="CLP",
                props={
                    PROP_FUEL_LOCATION_SOURCE: self.provider_name,
                    PROP_FUEL_LOCATION_SOURCE_ID: location_raw["id"],
                    PROP_FUEL_LOCATION_PREVENT_CACHE_CLEANUP: True,
                    "region": location_raw.get("region"),
                    "comuna": location_raw.get("comuna"),
                    "under_maintenance": bool(location_raw.get("en_mantenimiento_bandera")),
                    "ev_charging": bool(location_raw.get("electrolinera_bandera"))
                },
                next_update=self.next_update
            )
            if site_id not in self.location_cache:
                self.location_cache[site_id] = location
            else:
                await self.location_cache[site_id].update(location)
        return list(self.location_cache.values())

    def parse_fuels(self, fuels) -> list[Fuel]:
        """Parses fuel data."""
        output = []
        for fuel_raw in fuels:
            try:
                cost = float(fuel_raw["precio"])
            except (KeyError, TypeError, ValueError):
                continue
            if cost <= 0 or not fuel_raw.get("suministra", 1):
                continue
            valid_from = fuel_raw.get("precio_fecha")
            try:
                valid_from = datetime.strptime(
                    valid_from, CL_BENCINAENLINEA_PRICE_DATE_FORMAT
                ).isoformat()
            except (TypeError, ValueError):
                pass
            output.append(
                Fuel(
                    fuel_type=str(fuel_raw["nombre_corto"]).upper(),
                    cost=cost,
                    props={
                        "fuel_id": fuel_raw.get("id"),
                        "name": fuel_raw.get("nombre_largo"),
                        "unit": fuel_raw.get("unidad_cobro"),
                        "service": fuel_raw.get("tipo_atencion_nombre"),
                        "valid_from": valid_from
                    }
                )
            )
        return output
