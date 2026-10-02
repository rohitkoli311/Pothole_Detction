POTHOLEAI DEPLOYMENT

1. Put your EXISTING working models/best.pt into models/best.pt.
2. Push this folder to GitHub.
3. Deploy backend as a Render Web Service:
   Build: pip install -r backend/requirements.txt
   Start: gunicorn --chdir backend app:app
4. Copy the Render HTTPS URL into frontend/config.js.
5. Deploy the frontend folder to Netlify.
6. Open the Netlify HTTPS URL on your phone and allow camera, location and motion permissions.

Important: Netlify is frontend only. YOLO must run on the backend. Free hosting may sleep and SQLite/uploads are not permanent production storage.
