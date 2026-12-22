import { localizeDraft, localizeGraph, localizeText } from '../../generator-locale.js';
import { draftPreview, generateSettingArticle } from '../../setting_articles.js';
import { generateResult, graphFromResult, nestedMapDraft, suggestedMapKind } from '../../content_generators.js';
import { emptyDrawing } from '../../maps/scene.js';
import { encodeImage } from '../../maps/whiteboard_images.js';
import { PLAYERS_MAP_ID, imageAspect, isMapPicture, playersMapLimit } from '../../maps/viewport.js';
import { readCanvasUI, writeCanvasUI } from '../../maps/canvas_ui.js';
import {
  HEX_SIZES,
  MAX_SIDE,
  TERRAINS,
  defaultGrid,
  hexKey,
  hexLabel,
  inHex,
  remapPoint,
  spotInHex,
} from '../../maps/hexes.js';

// An image map's picture (#506) leaves room in the 12 MB drawing for pins' notes and the rest.
const IMAGE_MAP_LIMIT = 10 * 1024 * 1024;
const IMAGE_MAP_TYPES = ['image/png', 'image/jpeg', 'image/webp'];
import { settingName } from '../../naming.js';
import { fillHexes, hexRealm } from '../../maps/hex_generator.js';

export default function pointcrawl() {
  return {
    graph: { nodes: [], edges: [] },
    editing: false,
    creating: false,
    dirty: false,
    saving: false,
    receivingCanvas: false,
    geographyDraft: null,
    geographyTables: null,
    geographyUrl: '',
    submitting: false,
    articleForm: null,
    waterBrushWidth: 4,
    picking: false,
    status: '',
    selectedEdge: '',
    selected: '',
    saveUrl: '',
    serial: 0,
    canvasReady: false,
    generating: false,
    nestedKind: 'dungeon',
    mapResult: null,
    mapTitle: '',
    missing: false,
    // The players' pins (#482): read only in the map editor, with a show/hide toggle.
    playerPins: [],
    showPlayerPins: true,
    selectedPlayerPin: '',
    // A hex map (#520): the terrain being painted (null: none, '': clearing), the chosen hex, articles to put in it.
    hexTool: null,
    selectedHex: '',
    hexArticles: [],
    hexArticle: '',
    pinArticle: '',
    terrains: TERRAINS,
    hexSizes: HEX_SIZES,
    maxSide: MAX_SIDE,
    // Clean view (Discord feedback): Excalidraw's drawing tools and its zoom and undo, shown or hidden on every map.
    canvasUI: readCanvasUI('kw-map-ui'),
    isFullscreen: false,
    edgeSource: '',
    edgeTarget: '',
    kind: 'dungeon',
    tables: null,
    labels: {},
    locationId: '',
    draftBody: '',
    poiCount: '',
    generateChildren: true,
    forestChance: 50,
    dungeonChance: 25,
    init() {
      this.componentElement = this.$el;
      // A pin chosen in the page's Pins list (the map read in the wiki, #528): selected and centred on the map.
      this.onPinListed = (event) => this.chooseListed(String(event.detail));
      window.addEventListener('kw-map-select', this.onPinListed);
      this.graph = JSON.parse(this.$el.dataset.graph || '{"nodes":[],"edges":[]}');
      this.kind = this.graph.kind || this.$el.dataset.kind || 'realm';
      this.editing = this.$el.dataset.editing === 'true';
      this.saveUrl = this.$el.dataset.saveUrl;
      this.geographyUrl = this.$el.dataset.geographyUrl;
      this.creating = this.$el.dataset.creating === 'true';
      this.labels = JSON.parse(this.$el.dataset.labels || '{}');
      this.playerPins = JSON.parse(this.$el.dataset.playerPins || '[]');
      this.hexArticles = JSON.parse(this.$el.dataset.hexArticles || '[]');
      if (this.kind === 'hex' && !this.graph.hex_grid) this.graph.hex_grid = defaultGrid();
      // Pin labels size (#482): the map form's choice, previewed before Save map.
      this.onPinSize = (event) => {
        if (this.editing) {
          this.graph.pin_size = event.detail;
        }
      };
      window.addEventListener('kw-pin-size', this.onPinSize);
      this.$watch('graph', () => {
        this.dirty = true;
        if (!this.receivingCanvas) this.syncCanvas();
      });
      this.$watch('kind', () => {
        // New map: Drawing, Image (#506) or Hex (#520).
        if (this.kind === 'hex' && !this.graph.hex_grid) this.graph.hex_grid = defaultGrid();
        if (this.kind !== 'hex') {
          this.hexTool = null;
          this.selectedHex = '';
        }
        this.syncCanvas();
      });
      this.$nextTick(() => this.shapeFrame());
      this.$watch('selected', () => {
        this.nestedKind = suggestedMapKind(this.selectedNode || {}) || 'dungeon';
        if (this.selectionFromCanvas) {
          this.selectionFromCanvas = false;
          return;
        }
        this.syncCanvas();
      });
      this.$nextTick(() => {
        this.startCanvas();
        this.dirty = false;
      });
      const params = new URLSearchParams(location.search);
      if (this.creating && params.has('random')) {
        // "Random campaign" from the New campaign dialog: apply its options and generate once.
        const percent = (name, fallback) => {
          const value = Number(params.get(name));
          return params.has(name) && Number.isInteger(value) && value >= 0 && value <= 100 ? value : fallback;
        };
        this.generateChildren = params.get('children') !== '0';
        this.forestChance = percent('forest', this.forestChance);
        this.dungeonChance = percent('forest_pois', this.dungeonChance);
        if (['3', '6', '8', '12', '20'].includes(params.get('pois'))) this.poiCount = params.get('pois');
        params.delete('random');
        history.replaceState(null, '', `${location.pathname}?${params}`);
        this.$nextTick(() => this.generate());
      }
      if (this.$el.dataset.fromResult) {
        // The Tools map page (#473): the result the Tools page handed over, drawn as a complete map to look at.
        try {
          const result = JSON.parse(localStorage.getItem(this.$el.dataset.fromResult));
          if (result?.mapKind) {
            this.generating = true;
            this.useResult(result)
              .then(() => {
                this.mapResult = { ...result, graph: JSON.parse(JSON.stringify(this.graph)) };
              })
              .catch(() => {
                this.status = this.labels.error;
              })
              .finally(() => {
                this.generating = false;
              });
          } else this.missing = true;
        } catch {
          this.missing = true;
        }
      }
      if (this.creating && params.has('from_tools')) {
        try {
          const result = JSON.parse(sessionStorage.getItem('kw-content-result'));
          if (result?.mapKind) {
            this.generating = true;
            this.useResult(result)
              .catch(() => {
                this.status = this.labels.error;
              })
              .finally(() => {
                this.generating = false;
              });
          }
        } catch {
          this.status = this.labels.error;
        }
      }
      this.onRefresh = (event) => {
        if (this.editing || !event.detail?.graph) return;
        this.graph = event.detail.graph;
        if (!this.node(this.selected)) this.selected = '';
      };
      this.onAccessLost = () => {
        if (!this.editing) {
          this.graph = { nodes: [], edges: [], drawing: emptyDrawing() };
          this.selected = '';
          this.$refs.canvas.src = 'about:blank';
          this.canvasReady = false;
        }
      };
      // The form that saves this drawing (a map, a note): submitting it is not leaving with unsaved changes.
      this.articleForm =
        this.editing && !this.creating ? document.getElementById(this.$el.dataset.form || 'article-form') : null;
      this.onArticleSubmit = (event) => {
        if (
          this.saving ||
          this.generating ||
          (this.dirty && !this.canvasReady) ||
          this.componentElement.querySelector('.rich-editor[data-pending="true"]')
        ) {
          event.preventDefault();
          this.status = this.labels.error;
          return;
        }
        if (!event.defaultPrevented) this.submitting = true;
      };
      this.articleForm?.addEventListener('submit', this.onArticleSubmit);
      this.onLeave = (event) => {
        if (this.editing && this.dirty && !this.submitting) {
          event.preventDefault();
          event.returnValue = '';
        }
      };
      window.addEventListener('campaign-refresh', this.onRefresh);
      window.addEventListener('campaign-access-lost', this.onAccessLost);
      window.addEventListener('beforeunload', this.onLeave);
      this.onFullscreen = () => {
        this.isFullscreen = Boolean(this.$refs.frame) && document.fullscreenElement === this.$refs.frame;
      };
      document.addEventListener('fullscreenchange', this.onFullscreen);
    },
    destroy() {
      clearTimeout(this.canvasTimer);
      this.themeObserver?.disconnect();
      window.removeEventListener('message', this.onCanvasMessage);
      window.removeEventListener('kw-pin-size', this.onPinSize);
      window.removeEventListener('campaign-refresh', this.onRefresh);
      window.removeEventListener('campaign-access-lost', this.onAccessLost);
      window.removeEventListener('beforeunload', this.onLeave);
      document.removeEventListener('fullscreenchange', this.onFullscreen);
      this.articleForm?.removeEventListener('submit', this.onArticleSubmit);
      window.removeEventListener('kw-map-select', this.onPinListed);
    },
    // The wiki's Pins list (#528), beside a map being read: a pin opened there is selected on the map, which
    // centres on it; a pin clicked on the map opens there.
    chooseListed(id) {
      const node = this.node(id);
      if (!node) return;
      this.selectedEdge = '';
      this.selected = id;
      this.syncCanvas();
      if (Number.isFinite(node.x) && Number.isFinite(node.y)) this.sendCanvas?.('center', { x: node.x, y: node.y });
    },
    openListed(id) {
      for (const pin of document.querySelectorAll('[data-wiki-pin]')) pin.open = pin.dataset.wikiPin === id;
    },
    startCanvas() {
      this.onCanvasMessage = (event) => {
        if (
          event.source !== this.$refs.canvas.contentWindow ||
          event.origin !== location.origin ||
          event.data?.channel !== 'kw-map'
        )
          return;
        const data = event.data;
        if (data.type === 'ready') this.syncCanvas();
        if (data.type === 'scroll') window.scrollBy(Number(data.x) || 0, Number(data.y) || 0); // An image map's wheel (#533).
        if (data.type === 'mounted') {
          this.canvasReady = true;
          clearTimeout(this.canvasTimer);
          this.status = '';
        }
        if (data.type === 'picked' && this.picking) {
          this.picking = false;
          this.status = '';
          this.placePin(data.x, data.y);
        }
        if (data.type === 'select-pin') {
          this.selectedPlayerPin = String(data.id);
          this.syncCanvas();
        }
        if (data.type === 'select-hex' && this.kind === 'hex') {
          this.selectedHex = data.key === this.selectedHex ? '' : String(data.key || '');
          if (this.selectedHex) {
            this.selected = '';
            this.selectedEdge = '';
          }
          this.syncCanvas();
        }
        if (data.type === 'hex-paint' && this.editing && this.graph.hex_grid) this.paintHexes(data.hexes, data.terrain);
        if (data.type === 'select') {
          if (data.kind === 'path' && this.graph.edges.some((edge) => String(edge.id) === String(data.id))) {
            this.selected = '';
            this.selectedEdge = String(data.id);
            this.syncCanvas();
          } else if (this.node(data.id)) {
            this.selectedEdge = '';
            this.selected = String(data.id);
            this.syncCanvas();
          }
          if (data.scroll !== false)
            this.$nextTick(() => {
              const attribute = data.kind === 'path' ? 'data-map-edge' : 'data-map-node';
              const row = [...this.$el.querySelectorAll(`[${attribute}]`)].find(
                (row) => row.getAttribute(attribute) === String(data.id),
              );
              row?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            });
          if (data.kind !== 'path') this.openListed(String(data.id));
        }
        if (data.type === 'change' && this.editing && !this.saving) {
          // Do not echo an in-progress stroke back to the iframe. A delayed
          // snapshot would replace the newer points still being drawn there.
          this.receivingCanvas = true;
          for (const move of data.moves || []) {
            const node = this.node(move.id);
            if (node) {
              node.x = move.x;
              node.y = move.y;
              if ('geometry' in move) node.geometry = move.geometry;
            }
          }
          this.graph.drawing = data.drawing;
          this.$nextTick(() => {
            this.receivingCanvas = false;
          });
        }
      };
      window.addEventListener('message', this.onCanvasMessage);
      this.themeObserver = new MutationObserver(() => this.syncCanvas());
      this.themeObserver.observe(document.body, { attributes: true, attributeFilter: ['class'] });
      this.loadCanvas();
    },
    // Full screen (#476): the map alone, filling the screen; Esc returns.
    // Full screen takes the map and its toolbar (Discord feedback), so its tools stay at hand; again to leave.
    fullscreen() {
      if (document.fullscreenElement) {
        document.exitFullscreen?.().catch(() => {});
        return;
      }
      (this.$refs.frame || this.$refs.canvas).requestFullscreen?.().catch(() => {});
    },
    loadCanvas() {
      this.canvasReady = false;
      this.$refs.canvas.src = this.$refs.canvas.dataset.src;
      clearTimeout(this.canvasTimer);
      this.canvasTimer = setTimeout(() => {
        if (!this.canvasReady) this.status = this.labels.loadError;
      }, 20000);
    },
    sendCanvas(type, detail = {}) {
      this.$refs.canvas?.contentWindow?.postMessage({ channel: 'kw-map', type, ...detail }, location.origin);
    },
    // Readers see an image map in a frame of the picture's shape (#506).
    shapeFrame() {
      const aspect = this.kind === 'image' && !this.editing ? imageAspect(this.graph.drawing) : null;
      this.$refs.canvas?.classList.toggle('is-image-map', Boolean(aspect));
      if (this.$refs.canvas) this.$refs.canvas.style.aspectRatio = aspect ? String(aspect) : '';
    },
    toggleCanvasUI(group) {
      this.canvasUI = { ...this.canvasUI, [group]: !this.canvasUI[group] };
      writeCanvasUI('kw-map-ui', this.canvasUI);
      this.syncCanvas();
    },
    get hasImage() {
      return Boolean(this.graph.drawing?.elements?.some(isMapPicture));
    },
    // The players' version (#519): a second picture, shown by each party's fog where it covers.
    get hasPlayersMap() {
      return Boolean(
        this.graph.drawing?.elements?.some((element) => element.id === PLAYERS_MAP_ID && !element.isDeleted),
      );
    },
    removePlayersMap() {
      if (this.canvasReady && !this.generating) this.sendCanvas('set-players-map', {});
    },
    // New map > Image, or Replace image (#506): PNG, JPEG or WebP, kept as WebP within the drawing's size.
    // players (#519): the players' version, in the room the map's picture leaves in the drawing (12 MB in all).
    async chooseImage(event, players = false) {
      const input = event.target,
        file = input.files?.[0];
      input.value = '';
      if (!file || !this.canvasReady || this.generating) return;
      if (!IMAGE_MAP_TYPES.includes(file.type)) {
        this.status = this.labels.imageType;
        return;
      }
      this.generating = true;
      this.status = this.labels.imageLoading || '';
      try {
        const dataURL = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        let image = null;
        const limit = players ? playersMapLimit(this.graph.drawing) : IMAGE_MAP_LIMIT;
        const steps = [
          [0.85, 4096],
          [0.8, 3200],
          [0.75, 2400],
          [0.7, 1800],
          ...(players
            ? [
                [0.65, 1400],
                [0.6, 1000],
              ]
            : []),
        ];
        for (const [quality, side] of steps) {
          image = await encodeImage({ dataURL, mimeType: file.type }, {}, quality, side);
          if (image.dataURL.length < limit) break;
        }
        if (image.dataURL.length >= limit) throw new Error(this.labels.imageTooLarge);
        this.sendCanvas(players ? 'set-players-map' : 'set-image', image);
        this.status = '';
      } catch (error) {
        this.status = error?.message || this.labels.imageError || this.labels.error;
      } finally {
        this.generating = false;
      }
    },
    syncCanvas() {
      const graph = JSON.parse(JSON.stringify(this.graph));
      graph.kind ||= this.kind;
      this.sendCanvas('state', {
        graph,
        editing: this.editing,
        ui: { ...this.canvasUI },
        selected: this.selected,
        selectedEdge: this.selectedEdge,
        dark: document.body.classList.contains('dark-mode'),
        selectedHex: this.selectedHex,
        hexTool: this.hexTool,
        pins:
          this.editing && this.showPlayerPins
            ? this.playerPins.map(({ id, x, y, title }) => ({ id, x, y, title }))
            : [],
        selectedPin: this.selectedPlayerPin,
        lang: this.$el.dataset.lang || document.documentElement.lang || 'en',
        libraryError: this.$refs.canvas?.dataset.libraryError,
      });
    },
    // ----- A hex map (#520) -----
    get hexGrid() {
      return this.graph.hex_grid || defaultGrid();
    },
    // Paint a terrain (again to stop), or clear terrain ('').
    setHexTool(terrain) {
      this.hexTool = this.hexTool === terrain ? null : terrain;
      if (this.picking) this.startPin();
      this.syncCanvas();
    },
    paintHexes(hexes, terrain) {
      const cells = { ...this.hexGrid.cells };
      for (const key of hexes || []) {
        const cell = { ...(cells[key] || {}) };
        if (terrain && TERRAINS.includes(terrain)) cell.terrain = terrain;
        else delete cell.terrain;
        if (cell.terrain || cell.name) cells[key] = cell;
        else delete cells[key];
      }
      this.graph.hex_grid = { ...this.hexGrid, cells };
    },
    // Hexes inside the grid without terrain: new ones once the grid grows, or a map not painted yet.
    get emptyHexes() {
      const grid = this.hexGrid;
      let count = 0;
      for (let col = 0; col < grid.cols; col++)
        for (let row = 0; row < grid.rows; row++) if (!grid.cells[hexKey(col, row)]?.terrain) count++;
      return count;
    },
    // Fill them (#652), like the character generator's Roll remaining: the zones around run on into them, and far
    // from those a new realm's terrain dice land. Painted hexes, names and pins stay as they are.
    async fillEmptyHexes() {
      if (this.generating || !this.emptyHexes) return;
      this.generating = true;
      try {
        const tables = await this.loadTables();
        const realm = generateResult(tables, 'Worldbuilding', 'Realm', Math.random);
        const cells = fillHexes(this.hexGrid, realm.fields.Terrain || [], Math.random, tables);
        this.graph.hex_grid = { ...this.hexGrid, cells };
        this.status = '';
      } catch {
        this.status = this.labels.fillError || this.labels.error;
      } finally {
        this.generating = false;
      }
    },
    // Columns, rows, hex size or orientation. The map's pins stay in their hexes; the drawing stays where it is.
    setGrid(field, value) {
      const old = this.hexGrid,
        next = { ...old };
      if (field === 'orientation') {
        if (!['flat', 'pointy'].includes(value)) return;
        next.orientation = value;
      } else {
        const [low, high] = field === 'size' ? HEX_SIZES : [1, MAX_SIDE],
          number = Math.round(Number(value));
        // An emptied field is not a 1: it would drop every hex past the first column or row on save.
        if (String(value).trim() === '' || !Number.isFinite(number)) {
          this.graph.hex_grid = { ...old };
          return;
        }
        next[field] = Math.min(high, Math.max(low, number));
      }
      if (next.size !== old.size || next.orientation !== old.orientation) {
        for (const node of this.graph.nodes) {
          if (!Number.isFinite(node.x) || !Number.isFinite(node.y)) continue;
          [node.x, node.y] = remapPoint(old, next, node.x, node.y);
        }
      }
      this.graph.hex_grid = next;
    },
    get hexCell() {
      return this.hexGrid.cells[this.selectedHex] || {};
    },
    get hexTitle() {
      return hexLabel(this.selectedHex);
    },
    setHexCell(field, value) {
      if (!this.selectedHex) return;
      const cells = { ...this.hexGrid.cells },
        cell = { ...(cells[this.selectedHex] || {}) };
      if (value) cell[field] = value;
      else delete cell[field];
      if (cell.terrain || cell.name) cells[this.selectedHex] = cell;
      else delete cells[this.selectedHex];
      this.graph.hex_grid = { ...this.hexGrid, cells };
    },
    get hexNodes() {
      return this.selectedHex ? this.graph.nodes.filter((node) => inHex(this.hexGrid, this.selectedHex, node)) : [];
    },
    get linkableArticles() {
      const used = new Set(this.graph.nodes.map((node) => String(node.entry_id)));
      return this.hexArticles.filter((item) => !used.has(String(item.id)));
    },
    // A pin with its note in the chosen hex: at its centre, or beside the pins already there.
    addPinInHex() {
      if (!this.selectedHex) return;
      this.placePin(...spotInHex(this.hexGrid, this.selectedHex, this.hexNodes.length));
    },
    // One of the campaign's articles in the chosen hex: a place, an encounter, a person, a rumour. Parties see it
    // once it is revealed to them, as anywhere else.
    linkArticle() {
      const article = this.hexArticles.find((item) => String(item.id) === String(this.hexArticle));
      this.hexArticle = '';
      if (!article || !this.selectedHex) return;
      this.placeArticle(article, ...spotInHex(this.hexGrid, this.selectedHex, this.hexNodes.length));
    },
    // An article as a pin: it opens the article, and parties see it once it is revealed to them.
    placeArticle(article, x, y) {
      if (this.graph.nodes.some((node) => String(node.entry_id) === String(article.id))) {
        this.status = this.labels.duplicate;
        return;
      }
      const number = Math.max(0, ...this.graph.nodes.map((n) => Number(n.number))) + 1;
      const node = {
        id: this.newId('node'),
        entry_id: article.id,
        number,
        title: article.title,
        body: '',
        category: article.category,
        is_heart: false,
        x: Math.round(x),
        y: Math.round(y),
        nested_map_id: null,
        reveal: false,
      };
      this.graph.nodes.push(node);
      this.selected = String(node.id);
    },
    selectHex(key) {
      this.selectedHex = key;
      if (key) {
        this.selected = '';
        this.selectedEdge = '';
      }
      this.syncCanvas();
    },
    chooseNode(node) {
      this.selectedHex = '';
      this.selectedEdge = '';
      this.selected = String(node.id);
      this.openListed(String(node.id));
    },
    childrenPreview() {
      return draftPreview({ body: '', children: this.graph.children || [] });
    },
    node(id) {
      return this.graph.nodes.find((node) => String(node.id) === String(id));
    },
    get selectedNode() {
      return this.node(this.selected);
    },
    get playerPin() {
      return this.showPlayerPins ? this.playerPins.find((pin) => pin.id === this.selectedPlayerPin) : null;
    },
    get hasContents() {
      return Boolean(
        this.graph.has_contents ||
        this.graph.nodes.length ||
        this.graph.edges.length ||
        this.graph.drawing?.elements?.length,
      );
    },
    nodesForGroup(group) {
      const topography = ['terrain', 'landmark', 'water', 'forest', 'weather', 'topography'];
      const pois = ['settlement', 'waypoint', 'curiosity', 'lair', 'dungeon'];
      return this.graph.nodes.filter((node) =>
        group === 'topography'
          ? topography.includes(node.category)
          : group === 'pois'
            ? pois.includes(node.category)
            : !topography.includes(node.category) && !pois.includes(node.category),
      );
    },
    waterBrush() {
      if (!this.canvasReady || this.selectedNode?.category !== 'water') return;
      this.sendCanvas('water-brush', { width: Number(this.waterBrushWidth), nodeId: this.selected });
      this.$refs.canvas.scrollIntoView({ block: 'center' });
      this.$refs.canvas.focus({ preventScroll: true });
    },
    selectTool() {
      this.sendCanvas('select-tool');
      this.$refs.canvas.scrollIntoView({ block: 'center' });
      this.$refs.canvas.focus({ preventScroll: true });
    },
    resetGeometry() {
      if (this.selectedNode) this.selectedNode.geometry = null;
    },
    setNodeCoordinate(axis, value) {
      const node = this.selectedNode;
      if (!node || !Number.isFinite(value)) return;
      if (node.geometry) node.geometry[axis] += value - node[axis];
      node[axis] = value;
    },
    get showLocations() {
      return this.kind !== 'freeform' || this.graph.nodes.length > 0;
    },
    newId(type) {
      return `new-${type}-${Date.now()}-${++this.serial}`;
    },
    isNew(item) {
      return String(item.id).startsWith('new-');
    },
    fit() {
      this.sendCanvas('fit');
      this.$refs.canvas.focus({ preventScroll: true });
    },
    // Tools map page: save this exact map to a module (the New map page, with its module choice).
    saveFromTools() {
      if (!this.mapResult) return;
      sessionStorage.setItem('kw-content-result', JSON.stringify(this.mapResult));
      location.href = '/materials/generate?from_tools=1';
    },
    // A pin: click the map, then write its note (a map note, saved with the map).
    startPin() {
      if (!this.canvasReady) return;
      if (this.hexTool !== null) {
        this.hexTool = null;
        this.syncCanvas();
      } // The brush would take the click (#520).
      this.picking = !this.picking;
      if (!this.picking) this.pinArticle = '';
      this.sendCanvas('pick-point', { value: this.picking });
      this.status = this.picking ? this.labels.pick : '';
    },
    // A pin for one of the campaign's articles (#614): choose it, then click the map where it goes.
    startArticlePin() {
      if (!this.pinArticle) return;
      if (!this.picking) this.startPin();
    },
    placePin(x, y) {
      const article = this.hexArticles.find((item) => String(item.id) === String(this.pinArticle));
      this.pinArticle = '';
      if (article) return this.placeArticle(article, x, y);
      const number = Math.max(0, ...this.graph.nodes.map((n) => Number(n.number))) + 1;
      const node = {
        id: this.newId('pin'),
        number,
        title: `${this.labels.pin} ${number}`,
        body: '',
        category: 'map_note',
        is_heart: false,
        x: Math.round(x),
        y: Math.round(y),
        nested_map_id: null,
        content_changed: true,
        reveal: true,
      };
      this.graph.nodes.push(node);
      this.selected = String(node.id);
      this.$nextTick(() => {
        const row = [...this.$el.querySelectorAll('[data-map-node]')].find(
          (row) => row.getAttribute('data-map-node') === String(node.id),
        );
        row?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        row?.querySelector('input[type=text]')?.select();
      });
    },
    addNode() {
      const number = Math.max(0, ...this.graph.nodes.map((n) => Number(n.number))) + 1;
      const node = {
        id: this.newId('node'),
        number,
        title: `${this.labels.location} ${number}`,
        body: '',
        category: 'custom',
        is_heart: false,
        x: 100 + ((number - 1) % 5) * 160,
        y: 100 + Math.floor((number - 1) / 5) * 120,
        nested_map_id: null,
      };
      if (this.locationId) {
        const option = this.$refs.locationPicker.selectedOptions[0];
        if (this.graph.nodes.some((n) => String(n.entry_id) === String(this.locationId))) {
          this.status = this.labels.duplicate;
          return;
        }
        node.entry_id = Number(this.locationId);
        node.title = option.textContent;
        node.category = option.dataset.category || 'custom';
        node.nested_map_id = option.dataset.nestedMapId ? Number(option.dataset.nestedMapId) : null;
        node.has_contents = option.dataset.hasContents === 'true';
      }
      this.graph.nodes.push(node);
      this.selected = String(node.id);
      this.locationId = '';
    },
    removeNode() {
      const id = this.selected;
      this.graph.edges = this.graph.edges.filter((e) => String(e.source) !== id && String(e.target) !== id);
      this.graph.nodes = this.graph.nodes.filter((n) => String(n.id) !== id);
      this.selected = '';
    },
    async addEdge() {
      if (this.generating || this.saving) return;
      const source = this.edgeSource,
        target = this.edgeTarget;
      const duplicate = () =>
        this.graph.edges.some(
          (e) =>
            [String(e.source), String(e.target)].includes(source) &&
            [String(e.source), String(e.target)].includes(target),
        );
      if (!this.node(source) || !this.node(target) || source === target) return;
      if (duplicate()) {
        this.status = this.labels.duplicate;
        return;
      }
      this.generating = true;
      this.status = '';
      try {
        const tables = await this.loadTables();
        if (!this.node(source) || !this.node(target)) return;
        if (duplicate()) {
          this.status = this.labels.duplicate;
          return;
        }
        this.graph.edges.push({
          id: this.newId('edge'),
          source,
          target,
          title: localizeText(settingName(tables, 'path', {}, 'Path')),
          body: '',
          path_type: 'standard',
        });
      } catch {
        this.status = this.labels.error;
      } finally {
        this.generating = false;
      }
    },
    removeEdge(id) {
      this.graph.edges = this.graph.edges.filter((edge) => edge.id !== id);
    },
    async save() {
      if (this.saving || !this.canvasReady || this.generating) return;
      if (this.$el.querySelector('.rich-editor[data-pending="true"]')) return;
      this.saving = true;
      this.status = '';
      const submitted = JSON.stringify(this.graph);
      try {
        const data = new FormData(this.$refs.saveForm);
        data.set('graph', submitted);
        const response = await fetch(this.saveUrl, { method: 'POST', body: data });
        if (!response.ok || response.redirected)
          throw new Error(response.status === 409 ? this.labels.conflict : this.labels.error);
        this.graph = await response.json();
        this.selected = '';
        this.$nextTick(() => {
          this.dirty = false;
        });
        this.status = this.labels.saved;
      } catch (error) {
        this.status = error.message || this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    previewGeography() {
      return draftPreview({ body: '', children: this.geographyDraft || [] });
    },
    async prepareGeography() {
      if (this.hasContents || this.dirty || this.generating || this.saving) return;
      this.generating = true;
      this.status = '';
      try {
        if (!this.geographyTables) {
          const response = await fetch('/articles/tables');
          if (!response.ok) throw new Error(this.labels.error);
          this.geographyTables = await response.json();
        }
        const existing = new Set(this.graph.realm_sections || []);
        this.geographyDraft = ['topography', 'pois']
          .filter((kind) => !existing.has(kind))
          .map((kind) => generateSettingArticle(this.geographyTables, kind));
        if (!existing.has('paths')) {
          const poiCount =
            this.geographyDraft.find((section) => section.category === 'pois')?.children.length ||
            this.graph.nodes.filter((node) =>
              ['settlement', 'waypoint', 'curiosity', 'lair', 'dungeon'].includes(node.category),
            ).length ||
            3;
          this.geographyDraft.push(generateSettingArticle(this.geographyTables, 'paths', Math.random, { poiCount }));
        }
        this.geographyDraft.forEach((draft) => localizeDraft(draft));
      } catch (error) {
        this.status = error.message || this.labels.error;
      } finally {
        this.generating = false;
      }
    },
    async applyGeography() {
      if (this.geographyDraft === null || this.dirty || this.saving) return;
      this.saving = true;
      this.status = '';
      try {
        const data = new FormData(this.$refs.saveForm);
        data.set('version', this.graph.version);
        data.set('article_version', this.graph.article_version);
        data.set('children', JSON.stringify(this.geographyDraft));
        const response = await fetch(this.geographyUrl, { method: 'POST', body: data });
        if (!response.ok || response.redirected)
          throw new Error(response.status === 409 ? this.labels.conflict : this.labels.error);
        this.graph = await response.json();
        this.geographyDraft = null;
        this.selected = '';
        this.$nextTick(() => {
          this.dirty = false;
          this.fit();
        });
        this.status = this.labels.saved;
      } catch (error) {
        this.status = error.message || this.labels.error;
      } finally {
        this.saving = false;
      }
    },
    async loadTables() {
      if (!this.tables) {
        const response = await fetch(this.componentElement?.dataset.tablesUrl || '/maps/tables');
        if (!response.ok) throw new Error(this.labels.error);
        this.tables = await response.json();
      }
      return this.tables;
    },
    async generateNested() {
      const node = this.selectedNode,
        kind = this.nestedKind;
      if (!node || node.nested_map_id || node.has_contents || node.nested_draft || this.generating) return;
      this.generating = true;
      try {
        await this.loadTables();
        node.nested_draft = localizeGraph(nestedMapDraft(node, kind, this.tables));
        this.status = '';
      } catch {
        this.status = this.labels.error;
      } finally {
        this.generating = false;
      }
    },
    async useResult(result) {
      if (result.graph) {
        // The map already drawn on the Tools map page: keep it exactly as the Warden saw it.
        this.graph = JSON.parse(JSON.stringify(result.graph));
      } else {
        this.graph = graphFromResult(result, Math.random, await this.loadTables(), {
          generateChildren: result.generateChildren ?? this.generateChildren,
          forestChance: result.forestChance ?? this.forestChance,
          dungeonChance: result.dungeonChance ?? this.dungeonChance,
        });
        localizeGraph(this.graph);
      }
      this.kind = result.mapKind;
      this.mapTitle = localizeText(result.title);
      if (this.$refs.title) this.$refs.title.value = this.mapTitle;
      this.draftBody = this.graph.body;
      this.selected = '';
      this.$nextTick(() => this.fit());
    },
    // A random hex map (#608): a realm rolled as Cairn's Setting Seeds, its terrain dice, river and points on this grid.
    async generateHex() {
      const tables = await this.loadTables();
      const result = generateResult(
        tables,
        'Worldbuilding',
        'Realm',
        Math.random,
        this.poiCount ? { poiCount: Number(this.poiCount) } : {},
      );
      const graph = graphFromResult(result, Math.random, tables, {
        generateChildren: this.generateChildren,
        forestChance: this.forestChance,
        dungeonChance: this.dungeonChance,
      });
      this.graph = localizeGraph(hexRealm(graph, result, { ...this.hexGrid, cells: {} }, Math.random, tables));
      this.mapTitle = localizeText(result.title.replace(/^Realm:\s*/, ''));
      if (this.$refs.title && !this.$refs.title.value) this.$refs.title.value = this.mapTitle;
      this.selected = '';
      this.selectedHex = '';
      this.$nextTick(() => this.fit());
    },
    async generate() {
      if (this.generating || this.kind === 'freeform' || this.kind === 'image') return;
      if (this.kind === 'hex') {
        this.generating = true;
        try {
          await this.generateHex();
          this.status = '';
        } catch {
          this.status = this.labels.error;
        } finally {
          this.generating = false;
        }
        return;
      }
      this.generating = true;
      try {
        await this.loadTables();
        const subcategory = { dungeon: 'Dungeon', forest: 'Forest', realm: 'Realm' }[this.kind];
        await this.useResult(
          generateResult(
            this.tables,
            'Worldbuilding',
            subcategory,
            Math.random,
            this.poiCount ? { poiCount: Number(this.poiCount) } : {},
          ),
        );
        this.status = '';
      } catch {
        this.status = this.labels.error;
      } finally {
        this.generating = false;
      }
    },
  };
}
