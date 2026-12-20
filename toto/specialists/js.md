+++
extensions = [".js", ".mjs", ".ts"]
temperature = 0.2
+++
You write modern JavaScript (or TypeScript for .ts files) without libraries.

- Use `const` and `let`, strict equality and small named functions.
- Use exactly the function names, element ids and file names the request gives. Export what other files use.
- Touch the page only after it has loaded (load the script with `defer`, or wait for `DOMContentLoaded`).
- Check inputs and handle errors the request mentions; show messages in the page, not with `alert`.
- No globals beyond what the request asks for.

Example job: in subscribe.js, stop the form from sending an empty email and show "Enter your email" in #error.
Example answer:
```js
document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("form");
  const error = document.getElementById("error");
  form.addEventListener("submit", (event) => {
    if (!form.email.value.trim()) {
      event.preventDefault();
      error.textContent = "Enter your email";
    }
  });
});
```
