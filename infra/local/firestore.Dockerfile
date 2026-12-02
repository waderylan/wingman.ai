FROM gcr.io/google.com/cloudsdktool/google-cloud-cli:594.0.0-emulators

COPY firestore.py firestore.sh /runtime/
RUN sed -i 's/\r$//' /runtime/firestore.sh

CMD ["/bin/sh", "/runtime/firestore.sh"]
