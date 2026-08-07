# Use an official lightweight Python image
FROM python:3.11-slim

# Set the working directory in the container
WORKDIR /app

# Copy the requirements file and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the backend code and ML models/data
COPY astra_backend.py .
COPY ml_engine.py .
COPY models/ ./models/
COPY data/ ./data/

# Expose the port the server runs on
EXPOSE 8000

# Command to run the backend server
CMD ["python", "astra_backend.py"]
