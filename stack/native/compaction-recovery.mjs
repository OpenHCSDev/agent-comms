export async function compactionRecovery(preparation, ownerTools, signal) {
    // Historical chat forms are accepted inputs, not a required public ritual.
    const headings = ['Now', 'Uncommitted', 'Next'];
    const previousForm = new RegExp(
        '(?:^|\\n)' + headings.map(heading => `${heading}: [^\\r\\n]*`)
            .join('\\r?\\n(?:[ \\t]*\\r?\\n)*') + '(?=\\r?\\n|$)',
        'g',
    );
    const messages = [...preparation.messagesToSummarize, ...preparation.turnPrefixMessages];
    let previous = null;
    for (let index = messages.length - 1; index >= 0 && previous === null; index -= 1) {
        const message = messages[index];
        if (message.role !== 'assistant') continue;
        const text = typeof message.content === 'string' ? message.content : message.content
            .filter(block => block.type === 'text')
            .map(block => block.text).join('\n');
        const matches = [...text.matchAll(previousForm)];
        if (matches.length > 0) previous = matches.at(-1)[0].trim();
    }
    const work = await ownerTools.privateRecovery(signal);
    return [
        'Private recovery at compaction start:',
        ...(previous === null ? [] : [`Historical work statement:\n${previous}`]),
        work,
    ].join('\n\n');
}
