/** What a person sees and does on the dashboard. */
import { existsSync } from "node:fs";
import { chromium } from "playwright";
import { BASE, PLAIN, until } from "./home-assistant.mjs";

/** The visible text, also inside Home Assistant's own elements. Runs in the page. */
const visibleText = () => {
  let text = "";
  const visit = (node) => {
    if (node.nodeType === Node.TEXT_NODE) text += node.data;
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches("style, script")) return;
    const { display } = getComputedStyle(node);
    // An element with "display: contents" has no box of its own, but its children do.
    if (display !== "contents" && !node.checkVisibility({ visibilityProperty: true })) return;
    if (display !== "inline") text += " ";
    [...(node.shadowRoot ? node.shadowRoot.childNodes : []), ...node.childNodes].forEach(visit);
    if (display !== "inline") text += " ";
  };
  visit(document.body);
  return text.replace(/\s+/g, " ");
};

/** Cards that stick out of the window, and the page itself if it scrolls sideways. */
const tooWide = () => {
  const found = document.documentElement.scrollWidth > innerWidth ? ["the page"] : [];
  const visit = (root) =>
    root.querySelectorAll("*").forEach((element) => {
      if (element.matches("hui-card") && element.getBoundingClientRect().right > innerWidth + 1) {
        found.push((element.config || {}).name || element.localName);
      }
      if (element.shadowRoot) visit(element.shadowRoot);
    });
  visit(document);
  return found;
};

let browser;
export const openBrowser = async () => { browser = await chromium.launch(); };
export const closeBrowser = () => browser.close();

export class Dashboard {
  /** Open a window as one user. Under 600 px it is a phone with a touch screen. */
  static async open(login, width, { height = 900, scale = 1, sidebar = true } = {}) {
    const phone = width < 600;
    const context = await browser.newContext({
      viewport: { width, height }, deviceScaleFactor: scale, hasTouch: phone, isMobile: phone,
      locale: "en-GB", timezoneId: "UTC",
    });
    await context.addInitScript(([tokens, docked]) => {
      localStorage.setItem("hassTokens", tokens);
      if (!docked) localStorage.setItem("dockedSidebar", '"always_hidden"');
    }, [JSON.stringify(login), sidebar]);
    return new Dashboard(await context.newPage(), width, height);
  }

  constructor(page, width, height) {
    Object.assign(this, { page, width, height, errors: [] });
    page.setDefaultTimeout(15000);
    page.on("console", (message) => {
      if (["error", "warning"].includes(message.type())) this.errors.push(`${message.type()}: ${message.text()}`);
    });
    page.on("pageerror", (error) => this.errors.push(String(error.stack || error)));
  }

  goto(path) {
    return this.page.goto(BASE + path);
  }

  /** Wait until the page shows some texts and none of the others, then check its health. */
  async expect(shown, hidden = []) {
    let missing;
    let unwanted;
    try {
      await until("the expected page", async () => {
        const text = await this.page.evaluate(visibleText);
        missing = shown.filter((part) => !text.includes(part));
        unwanted = hidden.filter((part) => text.includes(part));
        return !missing.length && !unwanted.length;
      }, 20);
      await this.expectHealthy();
    } catch (error) {
      const picture = `failed-${Date.now()}-${this.width}px.png`;
      if (existsSync("/out")) await this.page.screenshot({ path: `/out/${picture}`, fullPage: true });
      const text = await this.page.evaluate(visibleText);
      throw new Error(`At ${this.width} px: ${error.message}. Missing: ${JSON.stringify(missing)}. `
        + `Unwanted: ${JSON.stringify(unwanted)}. Picture: ${picture}. The page says: ${text}`);
    }
  }

  async expectHealthy() {
    const broken = this.page.locator("hui-error-card, hui-warning").filter({ visible: true });
    // Report each console error once, not again in every later check.
    const problems = [...(await broken.allInnerTexts()).map((text) => `card error: ${text}`), ...this.errors.splice(0)];
    if (problems.length) throw new Error(problems.join("\n"));
  }

  async expectNoSidewaysScroll() {
    await this.page.setViewportSize({ width: 320, height: this.height });
    let wide;
    // Home Assistant needs a moment to lay the page out again.
    await until("the page fits", async () => !(wide = await this.page.evaluate(tooWide)).length, 5)
      .catch((error) => { throw new Error(`Too wide at 320 px: ${wide.join(", ")}`, { cause: error }); });
    await this.page.setViewportSize({ width: this.width, height: this.height });
  }

  card(name) {
    return this.page.locator("hui-tile-card", { has: this.page.getByText(name, { exact: true }) });
  }

  tap(name) {
    return this.card(name).tap();
  }

  /** Tap where the icon is, whatever element Home Assistant puts there. */
  tapIcon(name) {
    return this.card(name).locator("ha-tile-icon").tap({ force: true });
  }

  /** Return once Home Assistant has started everything this page asked for before. */
  settle() {
    return this.ask({ type: "get_config" });
  }

  /** Use the connection of the page itself. */
  ask(message) {
    return this.page.evaluate((data) => document.querySelector("home-assistant").hass.callWS(data), message);
  }
}

/** Add a user without admin rights, in a window of the owner. */
export const addUser = async (dashboard) => {
  const { user } = await dashboard.ask({ type: "config/auth/create", name: "Plain", group_ids: ["system-users"] });
  await dashboard.ask({ type: "config/auth_provider/homeassistant/create", user_id: user.id, ...PLAIN });
};
