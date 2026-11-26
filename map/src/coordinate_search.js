function installCoordinateSearch() {
  const button = document.getElementById("open-coordinate-search");
  const dialog = document.getElementById("coordinate-search");
  const form = document.getElementById("coordinate-search-form");
  const input = document.getElementById("coordinate-input");
  const error = document.getElementById("coordinate-error");

  button.addEventListener("click", () => {
    error.hidden = true;
    input.removeAttribute("aria-invalid");
    dialog.showModal();
    input.focus();
    input.select();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const parts = input.value.trim().split(/\s*,\s*|\s+/);
    const numbers = parts.filter(part => /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(part)).map(Number);
    if (parts.length !== 2 || numbers.length !== 2 || !map.options.maxBounds.contains(numbers)) {
      error.textContent = "Enter a latitude and longitude within the Ontario map area.";
      error.hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    const location = L.latLng(numbers);
    document.getElementById("region").value = "";
    dialog.close();
    const zoom = catalogue.layers
      .filter(layer => map.hasLayer(layerGroups[layer.id]))
      .reduce((highest, layer) => Math.max(highest, layer.minZoom || 0), Math.max(map.getZoom(), 10));
    map.setView(location, zoom, {animate: false});
    inspectLocation(location);
  });
}
