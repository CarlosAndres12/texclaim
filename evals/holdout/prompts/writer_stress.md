Write one complete document.

Genre: {genre}
Topic: {topic}
Language: {language}
Format: {format}
Length: {length}

Write as a careful author of this genre would. The document is fictional: invent plausible data, places, organisations and results, and do not name real living people as authors or subjects.

The document is a test case for a tool that traces which statements of a document rest on which others. Without saying so anywhere in the document, and while keeping it natural to read, include several instances of each of the following:

1. A sentence that reports several rows of a table at once (for example the values of three regions or three models in one sentence).
2. Conclusions or summary statements that overstate the results they rest on (a larger number, "every" where the results show "most", a cause where the results show an association, "eliminates" where they show "reduces").
3. Existential conclusions supported by any one of several results ("in at least one of the regions", "some of the models").
4. Statements repeated word for word in two places (for instance in the summary and in the body or the conclusions).
5. Forward references: an early sentence announcing a result that a later section establishes ("As Section 4 shows, ...").
6. Chains: a statement computed or concluded from another statement that itself rests on a table row or on a third statement.
7. Decoys: pairs of statements that share a number, a name or a topic but where neither rests on the other; a "therefore" or "so" placed next to a sentence that is not its real basis; two statements that rest on the same third statement but not on each other.
8. Year-on-year or before/after changes computed from two values given elsewhere in the document.

{format_note}

Reply with the files only. Put each file between a line `=== FILE: <file name> ===` and a line `=== END FILE ===`, with nothing before the first file and nothing after the last one.
