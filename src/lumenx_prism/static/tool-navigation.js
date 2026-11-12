(() => {
  const current = location.pathname === '/' ? '/tools/entities' : location.pathname.replace(/\/$/, '');
  for (const link of document.querySelectorAll('[data-prism-navigation] a')) {
    if (link.getAttribute('href') === current) link.setAttribute('aria-current', 'page');
  }
})();
