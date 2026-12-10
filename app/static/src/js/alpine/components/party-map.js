// A party's map (#467): what it was shown, under its fog, with its pins.
// Members place pins (party notes with a position); the Warden also uncovers the fog.
// The drawing is the same map iframe (maps/editor.html) as the article pages, in view mode.
import { imageAspect } from '../../maps/viewport.js';
import { readCanvasUI, writeCanvasUI } from '../../maps/canvas_ui.js';
import { PIN_COLORS } from '../../maps/scene.js';
import { adjacent, hexCovered, hexLabel, inHex, spotInHex } from '../../maps/hexes.js';

// A hex map's travel log (#520), newest first: each move with its hex's number and name.
export function travelEntries(travel, grid) {
  return (travel?.log || []).map((move, i) => ({
    key: `${i}-${move.hex}`,
    hex: move.hex,
    label: hexLabel(move.hex),
    name: grid?.cells?.[move.hex]?.name || '',
    at: move.at,
    by: move.by,
  }));
}

// A map of points' travel log (#604), newest first: each point the party reached, by its title.
export function pointEntries(travel, nodes) {
  const titles = new Map((nodes || []).map((node) => [String(node.id), node.title]));
  return (travel?.log || []).map((move, i) => ({
    key: `${i}-${move.node}`,
    node: String(move.node),
    title: titles.get(String(move.node)) || '?',
    at: move.at,
    by: move.by,
  }));
}

// Every pin on the map in one list (#525): the map's own pins (placed by the Warden, and shown to this party),
// in the map's order, then the party's pins.
export function listedPins(nodes, pins) {
  return [
    ...nodes.map((node) => ({
      key: `map-${node.id}`,
      kind: 'map',
      id: String(node.id),
      title: node.title,
      x: node.x,
      y: node.y,
    })),
    ...pins.map((pin) => ({
      key: `party-${pin.id}`,
      kind: 'party',
      id: String(pin.id),
      title: pin.title,
      x: pin.x,
      y: pin.y,
      color: (PIN_COLORS[pin.color] || PIN_COLORS.red)[0],
    })),
  ];
}

export default function partyMap() {
  return {
    graph: { nodes: [], edges: [] },
    pins: [],
    fog: null,
    fogVersion: 0,
    warden: false,
    labels: {},
    selected: '',
    selectedEdge: '',
    selectedPin: '',
    canvasReady: false,
    status: '',
    picking: false,
    draft: null,
    saving: false,
    fogTool: '',
    fogRadius: 60,
    preview: false,
    // A hex map (#520): the chosen hex, and where the party is with the hexes it went through.
    selectedHex: '',
    travel: { hex: null, log: [] },
    // Clean view (Discord feedback): the map's own controls, shown or hidden, as on every map.
    canvasUI: readCanvasUI('kw-map-ui'),
    isFullscreen: false,
    init() {
      const data = this.$el.dataset;
      this.graph = JSON.parse(data.graph);
      const state = JSON.parse(data.state);
      this.pins = state.pins;
      this.fog = state.fog;
      this.fogVersion = state.fog_version;
      if (state.travel) this.travel = state.travel;
      this.warden = data.warden === 'true';
      this.labels = JSON.parse(data.labels || '{}');
      this.urls = { state: data.stateUrl, fog: data.fogUrl, pins: data.pinsUrl, travel: data.travelUrl };
      this.csrf = data.csrf;
      this.onMessage = (event) => this.receive(event);
      window.addEventListener('message', this.onMessage);
      // An image map (#506): the frame takes the picture's shape, so the picture fills it.
      const aspect = this.graph.kind === 'image' ? imageAspect(this.graph.drawing) : null;
      this.$refs.canvas.classList.toggle('is-image-map', Boolean(aspect));
      if (aspect) this.$refs.canvas.style.aspectRatio = String(aspect);
      this.$refs.canvas.src = this.$refs.canvas.dataset.src;
      this.onFullscreen = () => {
        this.isFullscreen = Boolean(this.$refs.frame) && document.fullscreenElement === this.$refs.frame;
      };
      document.addEventListener('fullscreenchange', this.onFullscreen);
      // Players see new pins and newly uncovered fog without reloading.
      this.poll = setInterval(() => this.refresh(), 20000);
    },
    destroy() {
      window.removeEventListener('message', this.onMessage);
      clearInterval(this.poll);
      document.removeEventListener('fullscreenchange', this.onFullscreen);
    },
    send(type, detail = {}) {
      this.$refs.canvas.contentWindow?.postMessage({ channel: 'kw-map', type, ...detail }, location.origin);
    },
    sync() {
      this.send('state', {
        graph: JSON.parse(JSON.stringify(this.graph)),
        editing: false,
        ui: { ...this.canvasUI },
        selected: this.selected,
        selectedEdge: this.selectedEdge,
        selectedPin: this.selectedPin,
        pins: this.pins.map(({ id, x, y, title, movable, color }) => ({ id, x, y, title, movable, color })),
        fog: this.fog && JSON.parse(JSON.stringify(this.fog)),
        fogWarden: this.warden,
        dark: document.body.classList.contains('dark-mode'),
        selectedHex: this.selectedHex,
        party: this.travel?.hex || '',
        partyNode: this.isPoints ? (this.travel.node ?? '') : '',
        lang: document.documentElement.lang || 'en',
      });
    },
    receive(event) {
      if (
        event.source !== this.$refs.canvas.contentWindow ||
        event.origin !== location.origin ||
        event.data?.channel !== 'kw-map'
      )
        return;
      const data = event.data;
      if (data.type === 'ready') this.sync();
      if (data.type === 'scroll') window.scrollBy(Number(data.x) || 0, Number(data.y) || 0); // An image map's wheel (#533).
      if (data.type === 'mounted') this.canvasReady = true;
      if (data.type === 'select') {
        this.selectedPin = '';
        this.selectedHex = '';
        if (data.kind === 'path') {
          this.selected = '';
          this.selectedEdge = String(data.id);
        } else {
          this.selectedEdge = '';
          this.selected = String(data.id);
        }
        this.sync();
      }
      if (data.type === 'select-pin') {
        this.selected = '';
        this.selectedEdge = '';
        this.selectedPin = String(data.id);
        this.sync();
      }
      if (data.type === 'select-hex' && this.isHex) {
        this.selected = '';
        this.selectedEdge = '';
        this.selectedPin = '';
        this.selectedHex = data.key === this.selectedHex ? '' : String(data.key || '');
        this.sync();
      }
      if (data.type === 'picked') {
        this.picking = false;
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); // The pin dialog is on the page.
        this.draft = { x: data.x, y: data.y, title: '', body: '', color: 'red' };
        this.$nextTick(() => {
          this.$refs.pinDialog.showModal();
          this.$refs.pinTitle?.focus();
        });
      }
      if (data.type === 'fog-operation') this.fogOperation(data.operation);
      if (data.type === 'move-pin') this.movePin(data);
    },
    toggleCanvasUI(group) {
      this.canvasUI = { ...this.canvasUI, [group]: !this.canvasUI[group] };
      // The fog row hidden: a fog brush in use is put down, since its button is hidden.
      if (group === 'fog' && !this.canvasUI.fog && this.fogTool) {
        this.fogTool = '';
        this.send('fog-tool', { tool: '', radius: Number(this.fogRadius) });
      }
      writeCanvasUI('kw-map-ui', this.canvasUI);
      this.sync();
    },
    // Full screen (#476): the map alone, filling the screen; Esc returns.
    // Full screen takes the map and its toolbar (Discord feedback), fog tools included; again to leave.
    fullscreen() {
      if (document.fullscreenElement) {
        document.exitFullscreen?.().catch(() => {});
        return;
      }
      (this.$refs.frame || this.$refs.canvas).requestFullscreen?.().catch(() => {});
    },
    get selectedNode() {
      return this.graph.nodes.find((node) => String(node.id) === this.selected);
    },
    get selectedPath() {
      return this.graph.edges.find((edge) => String(edge.id) === this.selectedEdge);
    },
    get pin() {
      return this.pins.find((pin) => String(pin.id) === this.selectedPin);
    },
    startPin() {
      this.picking = !this.picking;
      this.send('pick-point', { value: this.picking });
      this.status = this.picking ? this.labels.pick : '';
    },
    form(fields) {
      const body = new FormData();
      body.set('csrf_token', this.csrf);
      for (const [key, value] of Object.entries(fields)) body.set(key, value);
      return body;
    },
    async post(url, fields) {
      const response = await fetch(url, {
        method: 'POST',
        body: this.form(fields),
        headers: { Accept: 'application/json' },
      });
      const data = await response.json().catch(() => ({}));
      return { ok: response.ok, status: response.status, data };
    },
    apply(state) {
      this.pins = state.pins;
      if (state.travel) this.travel = state.travel;
      if ('fog' in state) {
        this.fog = state.fog;
        this.fogVersion = state.fog_version;
      }
      if (this.selectedPin && !this.pin) this.selectedPin = '';
      this.sync();
    },
    async savePin() {
      if (!this.draft?.title.trim() || this.saving) return;
      this.saving = true;
      try {
        const result = await this.post(this.urls.pins, {
          x: this.draft.x,
          y: this.draft.y,
          title: this.draft.title,
          body: this.draft.body,
          color: this.draft.color || 'red',
        });
        if (!result.ok) throw new Error(result.status);
        this.$refs.pinDialog.close();
        this.draft = null;
        this.status = this.labels.pinSaved;
        this.apply(result.data);
        this.selectedPin = String(this.pins.at(-1)?.id || '');
        this.sync();
      } catch {
        this.status = this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    // A pin dragged to a new place (#482): its maker or the Warden.
    async movePin({ id, x, y }) {
      const result = await this.post(`${this.urls.pins}/${id}/move`, { x, y });
      if (result.ok) {
        this.status = this.labels.pinMoved || '';
        this.apply(result.data);
      } else {
        this.status = this.labels.error;
        this.sync();
      }
    },
    get pinList() {
      return listedPins(this.graph.nodes, this.pins);
    },
    pinColors: Object.entries(PIN_COLORS).map(([name, [fill]]) => ({ name, fill })),
    // A pin chosen in the list opens like a pin clicked on the map, and the map shows where it is (#533): the map
    // comes into view, centred on the pin.
    selectListed(item) {
      this.selectedEdge = '';
      this.selectedHex = '';
      if (item.kind === 'map') {
        this.selectedPin = '';
        this.selected = item.id;
      } else {
        this.selected = '';
        this.selectedPin = item.id;
      }
      this.sync();
      if (Number.isFinite(item.x) && Number.isFinite(item.y)) this.send('center', { x: item.x, y: item.y });
      (this.$refs.frame || this.$refs.canvas)?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
    },
    // "1 pin", "3 pins" (#482): every pin, the map's and the party's (#525).
    get pinCount() {
      const count = this.pinList.length;
      return `${count} ${count === 1 ? this.labels.pinOne : this.labels.pinMany}`;
    },
    async deletePin(pin) {
      if (!confirm(this.labels.deletePin)) return;
      const result = await this.post(`${this.urls.pins}/${pin.id}/delete`, {});
      if (result.ok) {
        this.selectedPin = '';
        this.apply(result.data);
      } else this.status = this.labels.error;
    },
    // Warden: fog tools and operations (the whiteboard's format, stored per party).
    setFogTool(tool) {
      this.fogTool = this.fogTool === tool ? '' : tool;
      this.send('fog-tool', { tool: this.fogTool, radius: Number(this.fogRadius) });
    },
    setRadius() {
      this.send('fog-tool', { tool: this.fogTool, radius: Number(this.fogRadius) });
    },
    togglePreview() {
      this.preview = !this.preview;
      this.send('fog-preview', { value: this.preview });
    },
    fogAction(type) {
      this.fogOperation({ id: crypto.randomUUID(), type });
    },
    async fogOperation(operation) {
      const result = await this.post(this.urls.fog, {
        payload: JSON.stringify({ operation, fog_version: this.fogVersion }),
      });
      if (result.ok || result.status === 409) {
        this.fog = result.data.fog;
        this.fogVersion = result.data.fog_version;
        this.sync();
        if (result.status === 409) this.status = this.labels.fogChanged;
      } else this.status = this.labels.error;
    },
    // ----- A hex map (#520) -----
    get isHex() {
      return this.graph.kind === 'hex' && Boolean(this.graph.hex_grid);
    },
    // Undo takes back the Warden's strokes, not the hexes the party uncovered by entering them.
    get canUndoFog() {
      return Boolean(this.fog?.enabled && this.fog.strokes?.some((stroke) => !stroke.travel));
    },
    get hexTitle() {
      return hexLabel(this.selectedHex);
    },
    // A hex under the fog shows players nothing of itself: not its name, terrain or what is in it.
    get hexHidden() {
      return !this.warden && hexCovered(this.fog, this.graph.hex_grid, this.selectedHex);
    },
    get hexCell() {
      return this.hexHidden ? {} : this.graph.hex_grid?.cells?.[this.selectedHex] || {};
    },
    get hexCovered() {
      return hexCovered(this.fog, this.graph.hex_grid, this.selectedHex);
    },
    get hexNodes() {
      return this.hexHidden
        ? []
        : this.graph.nodes.filter((node) => inHex(this.graph.hex_grid, this.selectedHex, node));
    },
    get hexPins() {
      return this.hexHidden ? [] : this.pins.filter((pin) => inHex(this.graph.hex_grid, this.selectedHex, pin));
    },
    get partyHere() {
      return Boolean(this.selectedHex) && this.travel?.hex === this.selectedHex;
    },
    // The Warden moves the party anywhere; a member one hex at a time, once the Warden placed it.
    get canTravel() {
      if (!this.selectedHex || this.partyHere) return false;
      return this.warden || adjacent(this.graph.hex_grid, this.travel?.hex, this.selectedHex);
    },
    // Each move with its hex's name, unless the Warden covered that hex again (players only).
    get travelLog() {
      return travelEntries(this.travel, this.graph.hex_grid).map((move) =>
        !this.warden && move.name && hexCovered(this.fog, this.graph.hex_grid, move.hex) ? { ...move, name: '' } : move,
      );
    },
    get partyHexLabel() {
      return this.hexName(this.travel?.hex);
    },
    // A map of points (#604): the party is at one of them, and the Warden marks the one it is headed for.
    get isPoints() {
      return !this.isHex && Boolean(this.travel) && 'node' in this.travel;
    },
    get partyAtPoint() {
      return this.isPoints && this.selected !== '' && String(this.travel.node) === this.selected;
    },
    get pointIsGoal() {
      return this.isPoints && this.selected !== '' && String(this.travel.goal) === this.selected;
    },
    get pointLog() {
      return pointEntries(this.travel, this.graph.nodes);
    },
    showPoint(id) {
      const node = this.graph.nodes.find((item) => String(item.id) === String(id));
      if (node) this.selectListed({ kind: 'map', id: String(node.id), x: node.x, y: node.y });
    },
    pointTitle(id) {
      return this.graph.nodes.find((node) => String(node.id) === String(id))?.title || '?';
    },
    async movePartyToPoint() {
      if (!this.isPoints || this.saving || this.selected === '') return;
      this.saving = true;
      try {
        const result = await this.post(this.urls.travel, { node: this.selected });
        if (!result.ok) throw new Error(result.status);
        this.status = this.labels.moved || '';
        this.apply(result.data);
      } catch {
        this.status = this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    // Where the party is headed (#604): the Warden marks it here, and Travel on the party page goes there.
    get goalLabel() {
      return this.hexName(this.travel?.goal);
    },
    get isGoal() {
      return Boolean(this.selectedHex) && this.travel?.goal === this.selectedHex;
    },
    // A hex's number, with its name unless the fog hides it from players.
    hexName(key) {
      if (!key) return '';
      const name = this.graph.hex_grid?.cells?.[key]?.name;
      return name && !(!this.warden && hexCovered(this.fog, this.graph.hex_grid, key))
        ? `${hexLabel(key)} · ${name}`
        : hexLabel(key);
    },
    async setGoal(key) {
      if (this.saving) return;
      this.saving = true;
      try {
        const result = await this.post(this.urls.travel, { goal: key });
        if (!result.ok) throw new Error(result.status);
        this.status = key ? this.labels.goalSet || '' : '';
        this.apply(result.data);
      } catch {
        this.status = this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    async moveParty() {
      if (!this.canTravel || this.saving) return;
      this.saving = true;
      try {
        const result = await this.post(this.urls.travel, { hex: this.selectedHex });
        if (result.status === 403) {
          // Someone moved the party a moment ago: show where it is now.
          this.saving = false;
          await this.refresh();
          this.status = this.labels.moveStale || this.labels.error;
          return;
        }
        if (!result.ok) throw new Error(result.status);
        this.status = this.labels.moved || '';
        this.apply(result.data);
      } catch {
        this.status = this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    async clearTravel() {
      if (!confirm(this.labels.clearLog)) return;
      const result = await this.post(this.urls.travel, { clear: '1' });
      if (result.ok) this.apply(result.data);
      else this.status = this.labels.error;
    },
    // A pin with its note in the chosen hex, beside what is already there.
    addPinInHex() {
      if (!this.selectedHex) return;
      const taken =
        this.pins.filter((pin) => inHex(this.graph.hex_grid, this.selectedHex, pin)).length +
        this.graph.nodes.filter((node) => inHex(this.graph.hex_grid, this.selectedHex, node)).length;
      const [x, y] = spotInHex(this.graph.hex_grid, this.selectedHex, taken);
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      this.draft = { x, y, title: '', body: '', color: 'red' };
      this.$nextTick(() => {
        this.$refs.pinDialog.showModal();
        this.$refs.pinTitle?.focus();
      });
    },
    showHex(key) {
      this.selected = '';
      this.selectedEdge = '';
      this.selectedPin = '';
      this.selectedHex = key;
      this.sync();
    },
    // The Warden uncovers or covers the chosen hex for this party.
    hexFog(type) {
      if (this.selectedHex && this.fog?.enabled)
        this.fogOperation({ id: crypto.randomUUID(), type, hexes: [this.selectedHex] });
    },
    when(at) {
      const date = new Date(at);
      return Number.isNaN(date.getTime())
        ? ''
        : date.toLocaleString(document.documentElement.lang || undefined, { dateStyle: 'medium', timeStyle: 'short' });
    },
    async refresh() {
      if (this.saving || this.picking || document.hidden) return;
      try {
        const response = await fetch(this.urls.state, { headers: { Accept: 'application/json' } });
        if (!response.ok) return;
        const state = await response.json();
        const known = {
          ...(this.isHex || this.isPoints ? { travel: this.travel } : {}),
          fog: this.fog,
          fog_version: this.fogVersion,
          pins: this.pins,
        };
        const changed = JSON.stringify(state) !== JSON.stringify(known);
        if (changed) this.apply(state);
      } catch {
        /* Offline for a moment: try again on the next tick. */
      }
    },
  };
}
