import Gio from 'gi://Gio';

const file = Gio.File.new_for_path(ARGV[0] ?? 'tiling.js');
const [, bytes] = file.load_contents(null);
const source = new TextDecoder().decode(bytes);
const start = source.indexOf('export function fitAllColumns(');
const end = source.indexOf('\nexport function getCycleWindowWidths', start);
const body = source.slice(start, end).replace('export function', 'function');
const Settings = { prefs: { horizontal_margin: 20, minimum_margin: 0, window_gap: 10 } };
let nextTimer = 1;
const timers = new Map();
const GLib = {
    PRIORITY_DEFAULT: 0,
    SOURCE_REMOVE: false,
    timeout_add(_priority, _delay, callback) {
        const id = nextTimer++;
        timers.set(id, callback);
        return id;
    },
    Source: { remove(id) { timers.delete(id); } },
};
let checks = 0;
function assert(condition, message) {
    checks++;
    if (!condition)
        throw new Error(message);
}
function makeWindow(options = {}) {
    return {
        get_compositor_private: () => true,
        allows_resize: () => true,
        ...options,
    };
}
function space(columns, width = 1920, x = 0) {
    const value = columns;
    value.selectedWindow = columns[0]?.[0];
    value.workArea = () => ({ width, x });
    value.layout = (_animate, options) => {
        value.layoutOptions = options;
        options.callback?.();
        value.offset = value._fitAllColumns?.x;
    };
    value.viewportMoveToX = offset => {
        value.offset = offset;
    };
    return value;
}
const run = (value, grabbing = false) => {
    const action = new Function('Settings', 'spaces', 'inGrab', 'isMaximized', 'GLib',
        `${body}; return fitAllColumns;`)(Settings, { activeSpace: value }, grabbing,
        w => !!w.maximized, GLib);
    action(null, value);
};
for (const count of [1, 2, 3, 7]) {
    const value = space(Array.from({ length: count }, () => [makeWindow()]), 1919, 137);
    run(value);
    const widths = value.map(column => column[0]._fitWidth);
    assert(widths.reduce((a, b) => a + b, 0) + (count - 1) * 10 + 40 === 1919,
        `exact work area allocation for ${count} columns`);
    assert(Math.max(...widths) - Math.min(...widths) <= 1, 'balanced rounding');
    assert(value.offset === 147, 'monitor-local work area origin');
    assert(value.layoutOptions.ensure === false, 'fit controls initial viewport');
}
const stacked = space([[makeWindow(), makeWindow()], [makeWindow()]]);
run(stacked);
assert(stacked[0][0]._fitWidth === stacked[0][1]._fitWidth, 'preserve stacked widths');
assert(stacked[0][0]._fitWidth === stacked[1][0]._fitWidth, 'count columns, not windows');
for (const options of [
    { fullscreen: true }, { maximized: true },
    { allows_resize: () => false }, { preferredWidth: { unit: '%', value: 50 } },
]) {
    const value = space([[makeWindow()], [makeWindow(options)]]);
    run(value);
    assert(!value.layoutOptions && value[0][0]._fitWidth === undefined,
        'constrained layout remains unchanged');
}
for (const value of [space([]), space([[makeWindow()], [makeWindow()]], 1)]) {
    run(value);
    assert(!value.layoutOptions, 'empty or insufficient work area');
}
const duringGrab = space([[makeWindow()]]);
run(duringGrab, true);
assert(!duringGrab.layoutOptions, 'no action during interactive grab');
const dying = space([[makeWindow()], [makeWindow({ get_compositor_private: () => null })]]);
run(dying);
assert(dying[0][0]._fitWidth === 1880, 'actorless windows excluded');
assert(dying[1][0]._fitWidth === undefined, 'actorless window untouched');
const repeated = space([[makeWindow()], [makeWindow()]]);
run(repeated);
const oldTimer = repeated._fitAllColumns.timeoutId;
run(repeated);
assert(!timers.has(oldTimer), 'repeated fit removes the previous timeout');
const fit = repeated._fitAllColumns;
const expire = timers.get(fit.timeoutId);
timers.delete(fit.timeoutId);
expire();
assert(!repeated._fitAllColumns, 'timeout releases the viewport');
assert(repeated.every(column => column.every(w => w._fitWidth === undefined)),
    'timeout releases widths for clients that ignore resize');
Settings.prefs.minimum_margin = 40;
const minimum = space([[makeWindow()]]);
run(minimum);
assert(minimum[0][0]._fitWidth === 1840, 'respect the layout minimum margin');
Settings.prefs.minimum_margin = 0;

// Exercise the actual layout methods while clients acknowledge resizes in
// separate frames. An acknowledgement must not restore the previous viewport.
const methods = source.slice(source.indexOf('    layoutColumnSimple('),
    source.indexOf('\n    queueLayout('));
const monitor = { x: 0, y: 0 };
let ensured = 0;
Object.assign(Settings.prefs, { animation_time: 0, vertical_margin: 0 });
const LayoutSpace = new Function('Settings', 'spaces', 'inGrab', 'isMaximized',
    'GLib', 'Topbar', 'Main', 'Easer', 'allocateDefault', 'ensureViewport',
    'centerWindow', `${body}; return class extends Array {
        static get [Symbol.species]() { return Array; }
        ${methods}
    };`)(Settings, {}, false, w => !!w.maximized, GLib,
    { panelBox: { height: 0 } }, { layoutManager: { primaryMonitor: monitor } },
    { addEase: (actor, properties) => Object.assign(actor, properties) },
    (column, height) => column.map(() => height / column.length),
    () => { ensured++; }, () => {});
const layoutSpace = new LayoutSpace();
for (let i = 0; i < 3; i++) {
    const w = makeWindow();
    w.frame = { x: 0, y: 0, width: 1000, height: 800 };
    w.clone = { x: 0, y: 0, targetX: 0, targetY: 0 };
    w.get_frame_rect = () => ({ ...w.frame });
    w.move_resize_frame = (_user, x, y, width, height) => {
        w.request = { x, y, width, height };
    };
    layoutSpace.push([w]);
}
Object.assign(layoutSpace, {
    _populated: true,
    monitor,
    showTopBar: true,
    targetX: -1500,
    cloneContainer: { width: 3060, x: -1500 },
    selectedWindow: layoutSpace[2][0],
    workArea: () => ({ x: 0, y: 0, width: 1920, height: 800 }),
    selectedIndex() { return this.findIndex(c => c.includes(this.selectedWindow)); },
    startAnimate() {},
    moveDone() {},
    emit() {},
    getWindows() { return this.flat(); },
    viewportMoveToX(x) {
        this.targetX = x;
        this.cloneContainer.x = x;
    },
});
run(layoutSpace);
assert(layoutSpace.targetX === 10, 'fit aligns the first layout');
for (const column of layoutSpace) {
    const w = column[0];
    Object.assign(w.frame, w.request);
    delete w._fitWidth; // resizeHandler accepts this client acknowledgement.
    layoutSpace.layout(true);
    assert(layoutSpace.targetX === 10, 'each asynchronous layout keeps columns visible');
    assert(ensured === 0, 'resize acknowledgement does not invoke focus-mode scrolling');
}
assert(!layoutSpace._fitAllColumns, 'last acknowledgement releases the fit transaction');
layoutSpace.layout(true);
assert(ensured === 1, 'normal focus-mode scrolling resumes for a later layout');

print(`${checks} assertions passed`);
