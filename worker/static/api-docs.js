// The API's documentation at /api/docs/ (app/views/api_docs.blood), drawn by Swagger UI.
window.addEventListener("DOMContentLoaded", function () {
  "use strict";
  var csrf = document.getElementById("swagger-ui").getAttribute("data-csrf");
  window.SwaggerUIBundle({
    url: "/api/schema/",
    dom_id: "#swagger-ui",
    deepLinking: true,
    presets: [window.SwaggerUIBundle.presets.apis],
    layout: "BaseLayout",
    requestInterceptor: function (request) {
      // Only to this site: another one would refuse a header it doesn't know.
      if (request.method && request.method !== "GET" && request.credentials === "same-origin") {
        request.headers["X-CSRFTOKEN"] = csrf;
      }
      return request;
    }
  });
});
