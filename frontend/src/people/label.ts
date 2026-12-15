/** How a person is named everywhere in the app (item 47, D-500): the nickname first, the full
 * name after it in brackets ("Mamaw (Emma Example)"), or just the full name. Never on public
 * pages: the server's snapshot builder copies only the full name. */
export type Named = { display_name: string; nickname?: string | null };

export function personLabel(person: Named): string {
  const nickname = person.nickname?.trim();
  if (!nickname || nickname.toLowerCase() === person.display_name.trim().toLowerCase()) {
    return person.display_name;
  }
  return `${nickname} (${person.display_name})`;
}

/** A picker's filter: the query matches the full name or the nickname, ignoring case and
 * accents. An empty query matches everyone. */
export function matchesPerson(person: Named, query: string): boolean {
  const wanted = fold(query.trim());
  if (!wanted) return true;
  return [person.display_name, person.nickname ?? ""].some((name) => fold(name).includes(wanted));
}

function fold(text: string): string {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

/** Sort people by how they're shown. */
export function byLabel(a: Named, b: Named): number {
  return personLabel(a).localeCompare(personLabel(b));
}
