// The links to another site open in a new tab; the links inside the documentation stay in the same one.
function openExternalLinksInNewTab() {
  document.querySelectorAll('article a[href^="http"]').forEach(function (link) {
    if (link.host !== window.location.host) {
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
  });
}
// document$ is the page observable of the theme: it also fires after an instant navigation
if (typeof document$ !== 'undefined') {
  document$.subscribe(openExternalLinksInNewTab);
} else {
  document.addEventListener('DOMContentLoaded', openExternalLinksInNewTab);
}
