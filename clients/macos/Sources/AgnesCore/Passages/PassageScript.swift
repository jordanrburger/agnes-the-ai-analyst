import Foundation
import WebKit

@MainActor
public protocol PassageScripting: AnyObject {
  func call(_ body: String, _ arguments: [String: Any]) async -> Any?
}

@MainActor
public enum PassageScript {
  public static let world = WKContentWorld.world(name: "agnes-passages")
  public static let handler = "selection"
  public static let timeout: TimeInterval = 2

  public static let read = "return passages.read(token, slot);"
  public static let mark = "return passages.mark(token, offsets, waiting);"
  public static let reveal = "return passages.reveal(token, start, end);"
  public static let hit = "return passages.hit(token, pageX, pageY);"

  public static let visible = "return passages.visible(token, offsets);"
  public static let clear = "passages.clear();"
  public static let selecting = "return passages.selecting();"
  public static let deselect = "passages.deselect();"

  public static let install = """
    (() => {
      const getter = (type, name) => Object.getOwnPropertyDescriptor(type.prototype, name).get;
      const bodyOf = getter(Document, 'body');
      const rootOf = getter(Document, 'documentElement');
      const parentOf = getter(Node, 'parentNode');
      const nameOf = getter(Node, 'nodeName');
      const typeOf = getter(Node, 'nodeType');
      const valueOf = getter(Node, 'nodeValue');
      const shadowOf = getter(Element, 'shadowRoot');
      const slotOf = getter(Element, 'assignedSlot');
      const hostOf = getter(ShadowRoot, 'host');
      const lengthOf = getter(CharacterData, 'length');
      const substring = CharacterData.prototype.substringData;
      const contains = Node.prototype.contains;
      const caretAt = Document.prototype.caretRangeFromPoint;
      const matches = Element.prototype.matches;
      const visibility = Element.prototype.checkVisibility;
      const makeWalker = Document.prototype.createTreeWalker;
      const makeRange = Document.prototype.createRange;
      const selectionOf = Document.prototype.getSelection;
      const sheets = Object.getOwnPropertyDescriptor(Document.prototype, 'adoptedStyleSheets');
      const channel = window.webkit.messageHandlers.selection;
      const MAX_TEXT = \(PassageLimits.text);
      const MAX_SELECTED = \(PassageLimits.selected);
      const MAX_NODES = 200000;
      const RECHECK = 500;
      const RECHECK_MAX = 8000;
      const SLICE = 50;
      const BUDGET = 500;
      const EMPHASIS = 6000;
      const CONTROL = 'a[href],area[href],button,input,select,textarea,summary,label,video,audio,[contenteditable],[role=button],[role=link],[tabindex],[onclick],[onmousedown],[onmouseup],[onpointerdown],[onpointerup],[ontouchstart],[ontouchend]';

      let snapshots = {};
      let placed = null;
      let look = null;
      let emphasis = 0;

      const selected = () => {
        const selection = selectionOf.call(document);
        return selection && selection.rangeCount > 0 && !selection.isCollapsed ? selection : null;
      };

      const skipped = (node) => {
        const parent = parentOf.call(node);
        const name = parent ? nameOf.call(parent) : '';
        return name === 'SCRIPT' || name === 'STYLE' || name === 'NOSCRIPT';
      };

      const excerpt = (range, cap, budget) => {
        const root = bodyOf.call(document) || rootOf.call(document);
        const opening = range.startContainer;
        const closing = range.endContainer;
        if (!root) return { text: '', whole: false };
        const walker = makeWalker.call(document, root, NodeFilter.SHOW_ALL, null);
        walker.currentNode = opening;
        const deadline = performance.now() + budget;
        let text = '';
        let seen = 0;
        for (let node = opening; node; node = walker.nextNode()) {
          seen += 1;
          if (seen > MAX_NODES || (seen % 64 === 0 && performance.now() > deadline)) return { text, whole: false };
          if (typeOf.call(node) !== 3) continue;
          if (node !== opening && node !== closing) {
            if (range.comparePoint(node, 0) > 0) return { text, whole: true };
            if (!range.intersectsNode(node)) continue;
          }
          if (!skipped(node)) {
            const from = node === opening ? range.startOffset : 0;
            const to = node === closing ? range.endOffset : lengthOf.call(node);
            const take = Math.min(to - from, cap - text.length);
            if (take > 0) text += substring.call(node, from, take);
          }
          if (text.length >= cap) return { text: /[\\uD800-\\uDBFF]$/.test(text) ? text.slice(0, -1) : text, whole: true };
          if (node === closing) return { text, whole: true };
        }
        return { text, whole: true };
      };

      const flatten = () => {
        const root = bodyOf.call(document) || rootOf.call(document);
        const parts = [];
        const pieces = [];
        let length = 0;
        if (!root) return { parts, text: '', over: false };
        const walker = makeWalker.call(document, root, NodeFilter.SHOW_ALL, null);
        const deadline = performance.now() + BUDGET;
        let seen = 0;
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          seen += 1;
          if (seen > MAX_NODES || (seen % 64 === 0 && performance.now() > deadline)) return { parts: [], text: '', over: true };
          if (typeOf.call(node) !== 3 || skipped(node)) continue;
          if (length + lengthOf.call(node) > MAX_TEXT) return { parts: [], text: '', over: true };
          const value = valueOf.call(node) || '';
          if (!value) continue;
          parts.push({ node, start: length, end: length + value.length });
          pieces.push(value);
          length += value.length;
        }
        return { parts, text: pieces.join(''), over: false };
      };

      const first = (parts, test) => {
        let low = 0;
        let high = parts.length;
        while (low < high) {
          const middle = (low + high) >> 1;
          if (test(parts[middle])) high = middle;
          else low = middle + 1;
        }
        return low;
      };

      const offsetOf = (flat, container, offset) => {
        for (const part of flat.parts) {
          if (part.node === container) return part.start + offset;
        }
        if (!container || typeOf.call(container) === 3) return -1;
        try {
          const boundary = makeRange.call(document);
          boundary.setStart(container, offset);
          boundary.collapse(true);
          const index = first(flat.parts, (part) => boundary.comparePoint(part.node, 0) > 0);
          return index < flat.parts.length ? flat.parts[index].start : flat.text.length;
        } catch (error) {
          return -1;
        }
      };

      const rangeFor = (flat, start, end) => {
        const opening = flat.parts[first(flat.parts, (part) => part.end > start)];
        const closing = flat.parts[first(flat.parts, (part) => part.end >= end)];
        if (!opening || !closing || start < opening.start || end <= start) return null;
        const range = makeRange.call(document);
        range.setStart(opening.node, start - opening.start);
        range.setEnd(closing.node, end - closing.start);
        return range;
      };

      const current = (token, slot) => {
        const snapshot = snapshots[slot];
        if (!snapshot || snapshot.token !== token) return null;
        const flat = flatten();
        return !flat.over && flat.text === snapshot.text ? flat : null;
      };

      const shown = (flat, at) => {
        const code = flat.text.charCodeAt(at);
        const from = code >= 0xdc00 && code <= 0xdfff ? at - 1 : at;
        const letter = rangeFor(flat, from, code >= 0xd800 && code <= 0xdbff ? from + 2 : at + 1);
        if (!letter) return false;
        const box = letter.getBoundingClientRect();
        if (!box.width || !box.height) return false;
        const holder = parentOf.call(letter.startContainer);
        if (getComputedStyle(holder).visibility !== 'visible') return false;
        return !visibility || visibility.call(holder, { visibilityProperty: true, opacityProperty: true });
      };

      const prepare = () => {
        if (look) return look;
        if (!window.CSS || !CSS.highlights || typeof Highlight !== 'function' || !sheets) return null;
        const seed = new Uint32Array(2);
        crypto.getRandomValues(seed);
        const name = 'x' + seed[0].toString(36) + seed[1].toString(36);
        const sheet = new CSSStyleSheet();
        sheet.replaceSync(
          '::highlight(' + name + '){background-color:rgba(250,204,21,.3);text-decoration:underline 2px rgba(212,114,6,.9)}' +
          '::highlight(' + name + 'w){background-color:rgba(250,204,21,.12);text-decoration:underline dashed 2px rgba(212,114,6,.9)}' +
          '::highlight(' + name + 'e){background-color:rgba(250,204,21,.65);text-decoration:underline 3px rgba(212,114,6,1)}');
        sheets.set.call(document, [...sheets.get.call(document), sheet]);
        look = { name, waiting: name + 'w', emphasised: name + 'e' };
        return look;
      };

      const paint = (name, ranges, priority) => {
        const copies = ranges.filter((range) => range).map((range) => range.cloneRange());
        if (!copies.length) {
          CSS.highlights.delete(name);
          return;
        }
        const highlight = new Highlight(...copies);
        highlight.priority = priority;
        CSS.highlights.set(name, highlight);
      };

      const repaint = () => {
        const places = placed ? placed.places : [];
        paint(look.name, places.filter((place) => !place.waiting).map((place) => place.range), 0);
        paint(look.waiting, places.filter((place) => place.waiting).map((place) => place.range), 0);
      };

      const deepest = (left, top) => {
        let found = Document.prototype.elementFromPoint.call(document, left, top);
        for (let depth = 0; found && depth < 64; depth += 1) {
          const root = shadowOf.call(found);
          const inner = root ? ShadowRoot.prototype.elementFromPoint.call(root, left, top) : null;
          if (!inner || inner === found) break;
          found = inner;
        }
        return found;
      };

      const actionable = (element) => {
        let node = element;
        for (let depth = 0; node && depth < 4096; depth += 1) {
          if (node instanceof SVGAElement || (node instanceof Element && matches.call(node, CONTROL))) return true;
          const slot = node instanceof Element ? slotOf.call(node) : null;
          node = slot || parentOf.call(node) || (node instanceof ShadowRoot ? hostOf.call(node) : null);
        }
        return !!node || getComputedStyle(element).cursor === 'pointer';
      };

      const verdict = (place, budget) => {
        try {
          const now = excerpt(place.range, place.text.length + 2, budget);
          return now.whole ? now.text === place.text : null;
        } catch (error) {
          return false;
        }
      };

      const drop = (places) => {
        if (!places.length) return;
        for (const place of places) place.range = null;
        repaint();
      };

      let rechecking = 0;
      let pause = RECHECK;
      let unchecked = 0;
      let cursor = 0;
      let lastCheck = -RECHECK_MAX;
      const recheck = () => {
        rechecking = 0;
        if (!placed || !look) return;
        const deadline = performance.now() + SLICE;
        const gone = [];
        while (unchecked > 0) {
          const place = placed.places[cursor % placed.places.length];
          cursor += 1;
          unchecked -= 1;
          if (place.range && verdict(place, SLICE) === false) gone.push(place);
          if (performance.now() > deadline) break;
        }
        drop(gone);
        lastCheck = performance.now();
        if (unchecked > 0) rechecking = setTimeout(recheck, pause);
      };
      const changes = new MutationObserver(() => {
        if (!placed) return;
        unchecked = placed.places.length;
        if (rechecking) return;
        pause = performance.now() - lastCheck < pause * 2 ? Math.min(pause * 2, RECHECK_MAX) : RECHECK;
        rechecking = setTimeout(recheck, pause);
      });

      const unmark = () => {
        placed = null;
        changes.disconnect();
        clearTimeout(rechecking);
        rechecking = 0;
        pause = RECHECK;
        unchecked = 0;
        cursor = 0;
        if (look) repaint();
      };

      const on = (node, at, left, top) => {
        if (at < 0 || at >= lengthOf.call(node)) return false;
        const letter = makeRange.call(document);
        letter.setStart(node, at);
        letter.setEnd(node, at + 1);
        for (const rect of letter.getClientRects()) {
          if (left >= rect.left && left <= rect.right && top >= rect.top && top <= rect.bottom) return true;
        }
        return false;
      };

      const api = {
        read(token, slot) {
          const flat = flatten();
          const selection = selected();
          let start = -1;
          let end = -1;
          if (selection && !flat.over) {
            const range = selection.getRangeAt(0);
            start = offsetOf(flat, range.startContainer, range.startOffset);
            end = offsetOf(flat, range.endContainer, range.endOffset);
          }
          if (slot > 0) snapshots[slot] = flat.over ? null : { token, text: flat.text };
          const placeless = selection && (flat.over || start < 0 || end <= start);
          return {
            text: flat.text,
            start,
            end,
            selected: placeless ? excerpt(selection.getRangeAt(0), MAX_SELECTED, BUDGET).text : '',
            over: flat.over
          };
        },
        mark(token, offsets, waiting) {
          const flat = current(token, 1);
          const style = offsets.length ? prepare() : look;
          unmark();
          if (!flat) return false;
          if (!style) return true;
          const places = [];
          for (let index = 0; index + 1 < offsets.length; index += 2) {
            const start = offsets[index];
            const end = offsets[index + 1];
            places.push({ range: rangeFor(flat, start, end), text: flat.text.slice(start, end), waiting: index / 2 < waiting });
          }
          placed = { token, places };
          repaint();
          changes.observe(document, { subtree: true, childList: true, characterData: true });
          return true;
        },
        visible(token, offsets) {
          const flat = current(token, 3);
          if (!flat) return null;
          const found = [];
          const deadline = performance.now() + BUDGET;
          for (let index = 0; index + 1 < offsets.length; index += 2) {
            if (performance.now() > deadline) return null;
            let start = offsets[index];
            let end = offsets[index + 1];
            while (start < end && /\\s/.test(flat.text.charAt(start))) start += 1;
            while (end > start && /\\s/.test(flat.text.charAt(end - 1))) end -= 1;
            if (start < end && shown(flat, start) && shown(flat, end - 1)) found.push(index / 2);
          }
          return found;
        },
        clear() {
          unmark();
        },
        selecting() {
          return !!selected();
        },
        deselect() {
          const selection = selected();
          if (selection) selection.removeAllRanges();
        },
        reveal(token, start, end) {
          const flat = current(token, 2);
          const range = flat ? rangeFor(flat, start, end) : null;
          let at = start;
          while (flat && at < end - 1 && /\\s/.test(flat.text.charAt(at))) at += 1;
          const head = range ? rangeFor(flat, at, at + 1) : null;
          const box = head ? head.getBoundingClientRect() : null;
          if (!box || (!box.width && !box.height)) return false;
          const holder = parentOf.call(head.startContainer);
          Element.prototype.scrollIntoView.call(holder, { block: 'center', inline: 'nearest', behavior: 'instant' });
          const now = head.getBoundingClientRect();
          const view = window.visualViewport;
          if (now.top < view.offsetTop || now.bottom > view.offsetTop + view.height) {
            window.scrollBy(0, now.top - view.offsetTop - Math.max(0, (view.height - Math.min(now.height, view.height)) / 2));
          }
          const style = prepare();
          if (style) {
            paint(style.emphasised, [range], 1);
            clearTimeout(emphasis);
            emphasis = setTimeout(() => CSS.highlights.delete(style.emphasised), EMPHASIS);
          }
          return true;
        },
        hit(token, pageX, pageY) {
          if (!placed || placed.token !== token || selected()) return [];
          const view = window.visualViewport;
          const left = pageX - (view.pageLeft - view.offsetLeft);
          const top = pageY - (view.pageTop - view.offsetTop);
          const element = deepest(left, top);
          if (!element || actionable(element)) return [];
          const caret = caretAt.call(document, left, top);
          const node = caret ? caret.startContainer : null;
          if (!node || typeOf.call(node) !== 3 || !contains.call(element, node)) return [];
          const at = [caret.startOffset - 1, caret.startOffset].find((index) => on(node, index, left, top));
          if (at === undefined) return [];
          const found = [];
          for (let index = 0; index < placed.places.length; index += 1) {
            const place = placed.places[index];
            if (!place.range || !place.range.isPointInRange(node, at) || !place.range.isPointInRange(node, at + 1)) continue;
            const state = verdict(place, BUDGET);
            if (state === true) found.push(index);
            if (state === false) drop([place]);
          }
          return found;
        }
      };
      Object.defineProperty(window, 'passages', { value: Object.freeze(api), writable: false, configurable: false });

      let last = false;
      let waiting = 0;
      const tell = () => {
        waiting = 0;
        const now = !!selected();
        if (now === last) return;
        last = now;
        channel.postMessage(now);
      };
      EventTarget.prototype.addEventListener.call(window, 'selectionchange', () => {
        if (!waiting) waiting = setTimeout(tell, 150);
      }, true);
    })();
    """

  public static func userScript() -> WKUserScript {
    WKUserScript(source: install, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: world)
  }
}

@MainActor
public final class WebPassageScript: NSObject, PassageScripting, WKScriptMessageHandler {
  private weak var view: WKWebView?
  public var onSelection: () -> Void = {}

  override public init() {
    super.init()
  }

  public func install(in configuration: WKWebViewConfiguration) {
    configuration.userContentController.addUserScript(PassageScript.userScript())
    configuration.userContentController.add(self, contentWorld: PassageScript.world, name: PassageScript.handler)
  }

  public func attach(_ view: WKWebView) { self.view = view }

  public func remove(from view: WKWebView) {
    view.configuration.userContentController.removeScriptMessageHandler(
      forName: PassageScript.handler, contentWorld: PassageScript.world)
    view.configuration.userContentController.removeAllUserScripts()
    onSelection = {}
    self.view = nil
  }

  public func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
    guard message.world == PassageScript.world, message.frameInfo.isMainFrame, let view, message.webView === view,
      PassageValue.bool(message.body) != nil
    else { return }
    onSelection()
  }

  public func call(_ body: String, _ arguments: [String: Any]) async -> Any? {
    guard let view else { return nil }
    return await withCheckedContinuation { continuation in
      let answer = Answer(continuation)
      Task {
        try? await Task.sleep(nanoseconds: UInt64(PassageScript.timeout * 1_000_000_000))
        answer.finish(nil)
      }
      view.callAsyncJavaScript(body, arguments: arguments, in: nil, in: PassageScript.world) { result in
        answer.finish(try? result.get())
      }
    }
  }

  @MainActor
  private final class Answer {
    private var continuation: CheckedContinuation<Any?, Never>?

    init(_ continuation: CheckedContinuation<Any?, Never>) {
      self.continuation = continuation
    }

    func finish(_ value: sending Any?) {
      continuation?.resume(returning: value)
      continuation = nil
    }
  }
}

public enum PassageValue {
  public static func bool(_ value: Any?) -> Bool? {
    guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
    return number.boolValue
  }

  public static func int(_ value: Any?) -> Int? {
    guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
    return Int(exactly: number.doubleValue)
  }

  public static func indexes(_ value: Any?, below count: Int) -> [Int] {
    guard let values = value as? [Any], values.count <= count else { return [] }
    let indexes = values.compactMap(int)
    return indexes.count == values.count && indexes.allSatisfy { (0..<count).contains($0) } ? indexes : []
  }
}

public struct PassageSnapshot: Equatable, Sendable {
  public let text: String
  public let start: Int
  public let end: Int
  public let selected: String
  public let over: Bool

  public static func decode(_ value: Any?) -> PassageSnapshot? {
    guard let fields = value as? [String: Any],
      let text = fields["text"] as? String, text.utf16.count <= PassageLimits.text,
      let selected = fields["selected"] as? String, selected.utf16.count <= PassageLimits.selected,
      let start = PassageValue.int(fields["start"]), let end = PassageValue.int(fields["end"]),
      let over = PassageValue.bool(fields["over"]), (-1...text.utf16.count).contains(start),
      (-1...text.utf16.count).contains(end)
    else { return nil }
    return PassageSnapshot(text: text, start: start, end: end, selected: selected, over: over)
  }
}
