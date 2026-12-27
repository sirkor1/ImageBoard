import type { Metadata } from "next";
import { feedTitles } from "./site-header";

export const metadata: Metadata = { title: `${feedTitles.hot} · ImageBoard` };

export { default } from "./feed/hot/page";
