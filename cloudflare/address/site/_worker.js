// <name>.pages.dev: hands every request to the OpenUA Worker (../README.md, "A shorter address").
export default {
  fetch(request, env) {
    return env.OPENUA.fetch(request);
  },
};
