import { SiteHeader } from "../../site-header";
import { TagPreferences } from "../../tags/preferences";
import { IgnoredTags } from "./ignored-tags";

export const metadata = { title: "Игнорируемые теги" };

export default function SettingsPage() {
  return (
    <>
      <SiteHeader />
      <main className="registration">
        <section className="card" aria-labelledby="ignored-title">
          <h1 id="ignored-title">Игнорируемые теги</h1>
          <p>Посты с этими тегами скрыты в общих лентах и лентах сообществ. На странице тега и в профиле автора их по-прежнему можно прочитать.</p>
          <TagPreferences><IgnoredTags /></TagPreferences>
        </section>
      </main>
    </>
  );
}
