export default {
  optimizeDeps: { exclude: ['lava89lib'] }, // Vite 7 and earlier need this line.
  build: { rolldownOptions: { input: ['index.html', 'profile.html', 'feed.html', 'post.html'] } },
};
