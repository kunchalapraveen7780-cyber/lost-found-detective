/** Load Google Maps only for a page that requested a map. */
const options = document.body.dataset;
let loading;

function mapsReady() {
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const src = new URL("https://maps.googleapis.com/maps/api/js");
      src.search = new URLSearchParams({
        key: options.mapsKey,
        loading: "async",
        callback: "detectiveMapsReady",
      });
      window.detectiveMapsReady = resolve;
      window.gm_authFailure = reject;
      const script = document.createElement("script");
      script.src = src.href;
      script.async = true;
      script.onerror = reject;
      document.head.append(script);
    });
  }
  return loading;
}

async function mapTools(target) {
  await mapsReady();
  const [{ Map }, { AdvancedMarkerElement }] = await Promise.all([
    google.maps.importLibrary("maps"),
    google.maps.importLibrary("marker"),
  ]);
  target.hidden = false;
  const center = { lat: Number(options.mapLat), lng: Number(options.mapLon) };
  const map = new Map(target, { center, zoom: 13, mapId: options.mapId, streetViewControl: false });
  return { map, AdvancedMarkerElement };
}

/** Update the same fields used by the manual and keyboard workflow. */
export async function initPicker(target, latitude, longitude, status) {
  if (!options.mapsKey) return;
  try {
    const { map, AdvancedMarkerElement } = await mapTools(target);
    const marker = new AdvancedMarkerElement({ map, title: "Selected report location" });
    const sync = () => {
      if (latitude.value && longitude.value && latitude.validity.valid && longitude.validity.valid) {
        marker.position = { lat: Number(latitude.value), lng: Number(longitude.value) };
        map.panTo(marker.position);
      } else {
        marker.position = null;
      }
    };
    latitude.addEventListener("input", sync);
    longitude.addEventListener("input", sync);
    map.addListener("click", ({ latLng }) => {
      latitude.value = latLng.lat().toFixed(6);
      longitude.value = latLng.lng().toFixed(6);
      sync();
      status.textContent = "Coordinates updated. You can edit them below.";
    });
    status.textContent = "Pick a point on the map or enter its coordinates below.";
  } catch {
    target.hidden = true;
    status.textContent = "Map unavailable. Enter the coordinates below.";
  }
}

/** Compare a pair of locations while keeping their coordinates available as text. */
export function comparisonMap(target, status) {
  let tools;
  let markers = [];
  return async (lost, found) => {
    const position = ({ latitude, longitude }) => ({ lat: latitude, lng: longitude });
    status.textContent = "Lost: " + lost.latitude + ", " + lost.longitude
      + " · Found: " + found.latitude + ", " + found.longitude;
    if (!options.mapsKey) return;
    try {
      const { map, AdvancedMarkerElement } = await (tools ??= mapTools(target));
      const points = [position(lost), position(found)];
      markers.forEach((marker) => { marker.map = null; });
      markers = points.map((point, index) => {
        const label = index ? "Found" : "Lost";
        const pin = document.createElement("span");
        pin.className = "map-pin";
        pin.textContent = label;
        const marker = new AdvancedMarkerElement({ map, title: label, position: point });
        marker.append(pin);
        return marker;
      });
      const bounds = new google.maps.LatLngBounds();
      points.forEach((point) => bounds.extend(point));
      map.fitBounds(bounds, 56);
      if (lost.latitude === found.latitude && lost.longitude === found.longitude) map.setZoom(16);
    } catch {
      target.hidden = true;
    }
  };
}
