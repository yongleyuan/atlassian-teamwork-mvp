/**
 * Google Picker integration (docs/setup/google-oauth.md → "How the Picker works").
 *
 * The browser asks Google Identity Services for its OWN short-lived drive.file token, used only to
 * display the Picker. That token never reaches our backend; we send only the picked file ids, and
 * the server verifies each id with its own server-side token (spec §10.4: provider tokens never go
 * to the frontend).
 */

/* eslint-disable @typescript-eslint/no-explicit-any */
declare global {
  interface Window {
    gapi?: any;
    google?: any;
  }
}

export interface PickerConfig { client_id: string; api_key: string; app_id: string; scope: string }

const loaded = new Map<string, Promise<void>>();

function loadScript(src: string): Promise<void> {
  if (!loaded.has(src)) {
    loaded.set(
      src,
      new Promise((resolve, reject) => {
        const el = document.createElement("script");
        el.src = src;
        el.async = true;
        el.onload = () => resolve();
        el.onerror = () => reject(new Error(`Could not load ${src}`));
        document.head.appendChild(el);
      }),
    );
  }
  return loaded.get(src)!;
}

/** Opens the Picker; resolves with the picked file/folder ids (empty if cancelled). */
export async function pickDriveFiles(cfg: PickerConfig): Promise<string[]> {
  await Promise.all([loadScript("https://apis.google.com/js/api.js"), loadScript("https://accounts.google.com/gsi/client")]);
  await new Promise<void>((resolve) => window.gapi.load("picker", resolve));

  const token: string = await new Promise((resolve, reject) => {
    const client = window.google.accounts.oauth2.initTokenClient({
      client_id: cfg.client_id,
      scope: cfg.scope,
      callback: (resp: { access_token?: string; error?: string }) =>
        resp.access_token ? resolve(resp.access_token) : reject(new Error(resp.error || "Google sign-in cancelled")),
    });
    client.requestAccessToken({ prompt: "" });
  });

  const picker = window.google.picker;
  return new Promise((resolve) => {
    const view = new picker.DocsView().setIncludeFolders(true).setSelectFolderEnabled(true);
    new picker.PickerBuilder()
      .addView(view)
      .enableFeature(picker.Feature.MULTISELECT_ENABLED)
      .setOAuthToken(token)
      .setDeveloperKey(cfg.api_key)
      .setAppId(cfg.app_id)
      .setCallback((data: any) => {
        if (data.action === picker.Action.PICKED) resolve((data.docs || []).map((d: any) => d.id));
        else if (data.action === picker.Action.CANCEL) resolve([]);
      })
      .build()
      .setVisible(true);
  });
}
