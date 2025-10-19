// Dark mode toggle with localStorage
(function(){
  const btn = document.getElementById('darkToggle');
  const root = document.documentElement;
  const saved = localStorage.getItem('theme') || 'light';
  if(saved==='dark'){ root.setAttribute('data-theme','dark'); document.body.classList.add('dark'); }
  btn && btn.addEventListener('click', function(){
    const isDark = root.getAttribute('data-theme')==='dark';
    root.setAttribute('data-theme', isDark?'light':'dark');
    document.body.classList.toggle('dark', !isDark);
    localStorage.setItem('theme', isDark?'light':'dark');
  });
})();
