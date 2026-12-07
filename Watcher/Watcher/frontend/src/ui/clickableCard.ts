/** A card that opens something: the pointer, and the card that rises a little with the colour of the theme on its edge. */
export const clickableCardSx = {
    cursor: 'pointer',
    transition: 'transform 0.15s ease, border-color 0.15s ease',
    '&:hover': { transform: 'translateY(-2px)', borderColor: 'primary.main' },
} as const;

/** The click on a card is not the click on what is a control in it (a button, a link, a switch). */
export const isInsideControl = (target: EventTarget | null) => !!(target as HTMLElement | null)?.closest('a, button, [role="button"], input, label');
