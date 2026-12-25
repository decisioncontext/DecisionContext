import { marked } from "marked";
import TurndownService from "turndown";

/**
 * Markdown <-> editor HTML for Living Specs. Agents and people write the same specs, so what the
 * editor does not understand must not be lost, and saving must not reformat lines nobody touched.
 */
export function markdownToHtml(md: string): string {
  const html = String(marked.parse(md || "", { async: false, gfm: true, breaks: false }));
  if (typeof DOMParser === "undefined" || !html.includes("checkbox")) return html;

  // marked writes checklists as plain bullets with an <input>; the editor needs its own markup.
  const doc = new DOMParser().parseFromString(html, "text/html");
  const boxOf = (li: Element) =>
    li.querySelector<HTMLInputElement>(
      ":scope > input[type=checkbox], :scope > p:first-child > input[type=checkbox]"
    );
  doc.querySelectorAll("ul").forEach((ul) => {
    const items = Array.from(ul.children);
    const boxes = items.map(boxOf);
    const isChecklist = boxes.every(Boolean);
    boxes.forEach((box, i) => {
      if (!box) return;
      if (isChecklist) {
        items[i].setAttribute("data-type", "taskItem");
        items[i].setAttribute("data-checked", String(box.hasAttribute("checked")));
        box.remove();
      } else {
        // Checkboxes mixed with plain bullets: keep them as text.
        box.replaceWith(box.hasAttribute("checked") ? "[x]" : "[ ]");
      }
    });
    if (isChecklist) ul.setAttribute("data-type", "taskList");
  });
  return doc.body.innerHTML;
}

function escapeLess(text: string): string {
  return TurndownService.prototype.escape
    .call(null, text)
    .replace(/(\w)\\_(?=\w)/g, "$1_") // snake_case needs no escaping
    .replace(/\\\[( |x)\\\]/g, "[$1]");
}

export function createMarkdownWriter(): (html: string) => string {
  const td = new TurndownService({
    headingStyle: "atx",
    bulletListMarker: "-",
    codeBlockStyle: "fenced",
    emDelimiter: "*",
    hr: "---",
  });
  td.escape = escapeLess;

  td.addRule("strikethrough", {
    filter: ["s", "del"],
    replacement: (content) => `~~${content}~~`,
  });

  // Turndown's own bullets are "-   text", which would count every list line as changed.
  td.addRule("listItem", {
    filter: "li",
    replacement: (content, node) => {
      const li = node as HTMLElement;
      const list = li.parentElement;
      const ordered = list?.nodeName === "OL";
      const index = list ? Array.from(list.children).indexOf(li) : 0;
      let marker = ordered ? `${Number(list?.getAttribute("start") || 1) + index}. ` : "- ";
      const indent = " ".repeat(marker.length);
      if (li.getAttribute("data-type") === "taskItem") {
        marker += li.getAttribute("data-checked") === "true" ? "[x] " : "[ ] ";
      }
      const text = content
        .trim()
        .replace(/\n{2,}(?=\s*(?:-|\d+\.) )/g, "\n")
        .replace(/\n(?=.)/g, `\n${indent}`);
      return marker + text + (li.nextElementSibling ? "\n" : "");
    },
  });

  td.addRule("tableCell", {
    filter: ["th", "td"],
    replacement: (content) => ` ${content.trim().replace(/\s*\n\s*/g, " ").replace(/\|/g, "\\|")} |`,
  });
  td.addRule("tableRow", {
    filter: "tr",
    replacement: (content, node) => {
      const row = node as HTMLElement;
      const line = `|${content}\n`;
      if (row !== row.closest("table")?.querySelector("tr")) return line;
      const divider = Array.from(row.children).map((cell) => {
        const align = cell.getAttribute("align");
        return ` ${align === "left" || align === "center" ? ":" : ""}---${
          align === "right" || align === "center" ? ":" : ""
        } |`;
      });
      return `${line}|${divider.join("")}\n`;
    },
  });
  td.addRule("table", {
    filter: "table",
    replacement: (content) => `\n\n${content.trim()}\n\n`,
  });

  return (html) => `${td.turndown(html).trim()}\n`;
}
