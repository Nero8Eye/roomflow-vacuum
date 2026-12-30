/* Stylesheet of the editor panel (rendered inside its shadow root). */

export const STYLES = `
:host {
  display: block;
  height: 100vh;
  height: 100dvh;
  overflow: auto;
  background: var(--primary-background-color, #fafafa);
  color: var(--primary-text-color, #212121);
  font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
  font-size: 14px;
  --accent: var(--primary-color, #03a9f4);
  --line: var(--divider-color, #e0e0e0);
  --card: var(--card-background-color, #fff);
  --muted: var(--secondary-text-color, #727272);
  --warn: #ff9800;
  --ok: #43a047;
  --bad: var(--error-color, #db4437);
  --quiet: #7e57c2;
}
* { box-sizing: border-box; }
.app { display: flex; flex-direction: column; min-height: 100%; }

.bar {
  position: sticky; top: 0; z-index: 5;
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 8px 16px; min-height: 56px;
  background: var(--app-header-background-color, var(--card));
  color: var(--app-header-text-color, var(--primary-text-color));
  border-bottom: 1px solid var(--line);
}
.bar h1 { margin: 0; font-size: 20px; font-weight: 500; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.bar ha-menu-button { display: none; margin-left: -8px; }
:host([narrow]) .bar ha-menu-button { display: inline-block; }

.tabs { display: flex; gap: 6px; padding: 10px 16px 0; flex-wrap: wrap; }
.tabs button { border-radius: 18px; padding: 6px 14px; }
.tabs button.sel { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
.content { padding: 8px 16px 72px; max-width: 1100px; width: 100%; }

button {
  font: inherit; cursor: pointer; color: var(--primary-text-color);
  background: var(--card); border: 1px solid var(--line); border-radius: 8px;
  padding: 8px 14px; min-height: 36px;
}
button:hover:not(:disabled) { border-color: var(--accent); }
button:disabled { opacity: .45; cursor: default; }
button.primary { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
button.danger { color: var(--bad); }
button.small { padding: 4px 10px; min-height: 30px; font-size: 13px; }
button.on { border-color: var(--accent); color: var(--accent); }

input[type=text], input[type=number], input[type=time], select {
  font: inherit; color: var(--primary-text-color); background: var(--card);
  border: 1px solid var(--line); border-radius: 8px; padding: 7px 10px; min-height: 36px; max-width: 100%; width: 100%;
}
input[type=number] { max-width: 140px; }
input[type=time] { max-width: 150px; }
input:focus, select:focus, button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

h2 { margin: 18px 0 8px; font-size: 18px; font-weight: 500; }
h3 { margin: 16px 0 6px; font-size: 14px; font-weight: 600; }
.hint { color: var(--muted); font-size: 12.5px; line-height: 1.45; margin: 6px 0; }
small { color: var(--muted); font-size: 12px; }

.card { border: 1px solid var(--line); border-radius: 12px; background: var(--card); padding: 12px 14px; margin: 10px 0; }
.card.problem { border-color: var(--bad); }
.head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.head b { font-size: 15px; }
.grow { flex: 1; min-width: 0; }

details { border: 1px solid var(--line); border-radius: 12px; background: var(--card); margin: 8px 0; }
details > summary { cursor: pointer; padding: 10px 14px; list-style: none; display: flex; align-items: center; gap: 10px; min-height: 48px; }
details > summary::-webkit-details-marker { display: none; }
details > summary::before { content: "▸"; color: var(--muted); transition: transform .15s; }
details[open] > summary::before { transform: rotate(90deg); }
details > .body { padding: 0 14px 14px; }
details.off > summary { opacity: .6; }

.field { display: flex; flex-direction: column; gap: 4px; margin: 10px 0; }
.field .lbl { font-size: 12.5px; color: var(--muted); }
.check { display: flex; align-items: flex-start; gap: 10px; margin: 6px 0; cursor: pointer; line-height: 1.35; min-height: 26px; }
.check input { width: 20px; height: 20px; margin: 0; flex: none; accent-color: var(--accent); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.grid3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0 16px; }
.row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.days { display: flex; gap: 4px; flex-wrap: wrap; }
.days button { min-width: 40px; padding: 4px 8px; border-radius: 16px; }
.days button.sel { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }

.pill { font-size: 12px; padding: 2px 10px; border-radius: 12px; background: var(--line); color: var(--primary-text-color); white-space: nowrap; }
.pill.done, .pill.st-done { background: color-mix(in srgb, var(--ok) 25%, var(--card)); }
.pill.st-due { background: color-mix(in srgb, var(--accent) 22%, var(--card)); }
.pill.st-cleaning { background: color-mix(in srgb, var(--accent) 45%, var(--card)); }
.pill.st-occupied, .pill.st-waiting { background: color-mix(in srgb, var(--warn) 25%, var(--card)); }
.pill.st-quiet { background: color-mix(in srgb, var(--quiet) 25%, var(--card)); }
.pill.st-skipped, .pill.st-not_due, .pill.st-off, .pill.st-outside_window { background: var(--line); color: var(--muted); }
.pill.st-unreachable, .pill.st-problem, .pill.st-unavailable { background: color-mix(in srgb, var(--bad) 22%, var(--card)); }

.rooms { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; }
.room { border: 1px solid var(--line); border-radius: 12px; background: var(--card); padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
.room .meta { color: var(--muted); font-size: 12.5px; }
.room .note { font-size: 12.5px; color: var(--warn); }
.progress { height: 6px; border-radius: 3px; background: var(--line); overflow: hidden; }
.progress span { display: block; height: 100%; background: var(--accent); transition: width .5s; }

.log { list-style: none; margin: 6px 0 0; padding: 0; max-height: 220px; overflow: auto; }
.log li { display: grid; grid-template-columns: 110px 1fr; gap: 8px; padding: 4px 0; border-bottom: 1px solid var(--line); font-size: 13px; }
.log li time { color: var(--muted); font-variant-numeric: tabular-nums; }
.warn { border: 1px solid var(--warn); background: color-mix(in srgb, var(--warn) 12%, var(--card)); border-radius: 10px; padding: 8px 12px; margin: 8px 0; }
.empty { color: var(--muted); padding: 24px 0; text-align: center; }

.toast { position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%); background: #323232; color: #fff; padding: 10px 18px; border-radius: 8px;
  z-index: 10; max-width: calc(100vw - 32px); box-shadow: 0 2px 8px rgba(0,0,0,.35); }
.toast.error { background: var(--bad); }
.toast[hidden] { display: none; }

@media (max-width: 800px) {
  .bar { padding: 6px 12px; }
  .content { padding: 8px 12px 72px; }
  .tabs { padding: 8px 12px 0; }
  input[type=text], input[type=number], input[type=time], select, button { min-height: 44px; font-size: 16px; }
  button.small { min-height: 38px; }
  .grid2, .grid3 { grid-template-columns: 1fr; }
  .log li { grid-template-columns: 1fr; gap: 0; }
}
`;
