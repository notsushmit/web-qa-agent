for (const radio of document.querySelectorAll('input[name="method"]')) {
  radio.addEventListener("change", () => {
    document.getElementById("delivery").textContent = radio.dataset.delivery;
    document.getElementById("total").textContent = radio.dataset.total;
  });
}
