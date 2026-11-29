import Gio from 'gi://Gio';

const file = Gio.File.new_for_path(ARGV[0] ?? 'tiling.js');
const [, bytes] = file.load_contents(null);
const source = new TextDecoder().decode(bytes);
const start = source.indexOf('export function fitAllColumns(');
const end = source.indexOf('\nexport function getCycleWindowWidths', start);
const body = source.slice(start, end).replace('export function', 'function');
const Settings = {prefs: {horizontal_margin: 20, window_gap: 10}};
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
    value.workArea = () => ({width, x});
    value.layout = (_animate, options) => {
        value.layoutOptions = options;
        options.callback();
    };
    value.viewportMoveToX = offset => { value.offset = offset; };
    return value;
}
const run = (value, grabbing = false) => {
    const action = new Function('Settings', 'spaces', 'inGrab', 'isMaximized',
        `${body}; return fitAllColumns;`)(Settings, {activeSpace: value}, grabbing,
        w => !!w.maximized);
    action(null, value);
};
for (const count of [1, 2, 3, 7]) {
    const value = space(Array.from({length: count}, () => [makeWindow()]), 1919, 137);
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
    {fullscreen: true}, {maximized: true},
    {allows_resize: () => false}, {preferredWidth: {unit: '%', value: 50}},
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
const dying = space([[makeWindow()], [makeWindow({get_compositor_private: () => null})]]);
run(dying);
assert(dying[0][0]._fitWidth === 1880, 'actorless windows excluded');
assert(dying[1][0]._fitWidth === undefined, 'actorless window untouched');
print(`${checks} assertions passed`);
