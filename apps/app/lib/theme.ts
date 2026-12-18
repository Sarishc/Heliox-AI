/** Dark unless the person chose light. Storage can be blocked, and then the choice lasts until the next load. */
const KEY = "heliox_theme";

/** Runs in <head>, before the page is drawn, so that a light page never flashes dark. */
export const APPLY_THEME = `try{if(localStorage.getItem("${KEY}")==="light")document.documentElement.classList.add("light")}catch(e){}`;

export const isLightTheme = () => document.documentElement.classList.contains("light");

export function chooseTheme(light: boolean) {
  document.documentElement.classList.toggle("light", light);
  try {
    localStorage.setItem(KEY, light ? "light" : "dark");
  } catch {
    // Not remembered
  }
}
