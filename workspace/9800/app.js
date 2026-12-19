const b = document.getElementById('cta');
const m = document.getElementById('msg');

b.addEventListener('click', () => {
  b.disabled = true;
  b.textContent = 'Столик забронирован';
  m.textContent = '22:30 · держим 20 минут. Ждём вас.';
  setTimeout(() => {
    b.disabled = false;
    b.textContent = 'Забронировать стол';
    m.textContent = '';
  }, 4000);
});
