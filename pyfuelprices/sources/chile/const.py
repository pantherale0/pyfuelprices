"""CL Sources consts."""

CL_BENCINAENLINEA_ID = "bencinaenlinea"
CL_BENCINAENLINEA_API = "https://api.bencinaenlinea.cl/api"
CL_BENCINAENLINEA_STATIONS = f"{CL_BENCINAENLINEA_API}/busqueda_estacion_filtro"
CL_BENCINAENLINEA_BRANDS = f"{CL_BENCINAENLINEA_API}/marca_ciudadano"
CL_BENCINAENLINEA_TIMEOUT = 60
# The stations endpoint returns the whole country in a single response,
# keep it for a while so several configured areas share one download.
CL_BENCINAENLINEA_DATASET_TTL_MINUTES = 30
CL_BENCINAENLINEA_PRICE_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
