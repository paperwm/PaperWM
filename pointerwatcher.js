import GLib from 'gi://GLib';

import { Utils } from './imports.js';

/*
  Calls back when the pointer moves.

  GNOME Shell 51 removed its private ui/pointerWatcher.js module. From GNOME 50
  on, Shell only runs as a Wayland compositor, where mutter emits
  MetaCursorTracker::position-invalidated on every pointer motion, so we
  connect to that.

  On GNOME 45-49 Shell can still be an X11 compositor, where mutter only emits
  that signal for events over Shell's own actors, not over client windows. So
  there we poll the pointer, as Shell's former pointerWatcher.js did.
*/

const POLL_INTERVAL_MS = 100;

let watcher = null;

export function enable() {
    watcher = new PointerWatcher();
}

export function disable() {
    watcher.destroy();
    watcher = null;
}

/**
 * Calls `callback(x, y)` whenever the pointer moves.
 *
 * @param {Function} callback
 * @returns {object} the watch, to pass to `removeWatch`
 */
export function addWatch(callback) {
    return watcher.addWatch(callback);
}

/**
 * @param {object} watch a watch returned by `addWatch`
 */
export function removeWatch(watch) {
    watcher.removeWatch(watch);
}

class PointerWatcher {
    constructor() {
        this._watches = new Set();
        this._cursorTracker = null;
        this._positionInvalidatedId = 0;
        this._timeoutId = 0;
        [this._pointerX, this._pointerY] = global.get_pointer();
    }

    addWatch(callback) {
        // Bring the position up to date first, so the new watch isn't
        // called for where the pointer already is.
        this._updatePointer();

        const watch = { callback };
        this._watches.add(watch);
        if (this._watches.size === 1)
            this._startWatching();

        return watch;
    }

    removeWatch(watch) {
        this._watches.delete(watch);
        if (this._watches.size === 0)
            this._stopWatching();
    }

    destroy() {
        this._watches.clear();
        this._stopWatching();
    }

    _startWatching() {
        if (Utils.version[0] >= 50) {
            this._cursorTracker = global.backend.get_cursor_tracker();
            this._positionInvalidatedId = this._cursorTracker.connect(
                'position-invalidated', () => this._updatePointer());
            return;
        }

        this._timeoutId = GLib.timeout_add(
            GLib.PRIORITY_DEFAULT, POLL_INTERVAL_MS, () => {
                this._updatePointer();
                return GLib.SOURCE_CONTINUE;
            });
        GLib.Source.set_name_by_id(this._timeoutId, '[paperwm] pointer watcher');
    }

    _stopWatching() {
        if (this._positionInvalidatedId) {
            this._cursorTracker.disconnect(this._positionInvalidatedId);
            this._positionInvalidatedId = 0;
        }
        this._cursorTracker = null;

        if (this._timeoutId) {
            GLib.source_remove(this._timeoutId);
            this._timeoutId = 0;
        }
    }

    _updatePointer() {
        const [x, y] = global.get_pointer();
        if (x === this._pointerX && y === this._pointerY)
            return;

        this._pointerX = x;
        this._pointerY = y;

        // Callbacks may add or remove watches, so call the watches present
        // now that haven't been removed by an earlier callback.
        for (const watch of [...this._watches]) {
            if (this._watches.has(watch))
                watch.callback(x, y);
        }
    }
}
