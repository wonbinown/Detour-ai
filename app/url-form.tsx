"use client";

import { useState, type FormEvent } from "react";

export default function UrlForm() {
  const [url, setUrl] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // TODO: 기존 DETOUR frontend의 POST /api/analyze 호출 흐름에 연결
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row">
      <label htmlFor="url" className="sr-only">
        분석할 웹사이트 URL
      </label>
      <input
        id="url"
        type="url"
        required
        value={url}
        onChange={(event) => setUrl(event.target.value)}
        placeholder="https://example.com"
        className="min-w-0 flex-1 rounded-md border border-stone-300 bg-white px-3 py-2 font-mono text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-600"
      />
      <button
        type="submit"
        disabled={!url.trim()}
        className="rounded-md bg-stone-900 px-4 py-2 text-sm font-medium text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-600 disabled:cursor-not-allowed disabled:bg-stone-400"
      >
        분석 시작
      </button>
    </form>
  );
}
