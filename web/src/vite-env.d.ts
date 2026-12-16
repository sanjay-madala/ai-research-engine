/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  readonly VITE_ACTOR?: string
  readonly VITE_ROLE?: string
  readonly VITE_PROJECT_ID?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
