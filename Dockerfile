# PowerVS Datacenter Reporter - Code Engine Batch Job
FROM python:3.11-slim

# Install required system packages
RUN apt-get update && apt-get install -y \
    curl \
    wget \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# Install IBM Cloud CLI
RUN curl -fsSL https://clis.cloud.ibm.com/install/linux | sh

# Verify IBM Cloud CLI installation
RUN ibmcloud version

# Install required Python packages
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Create app directory
WORKDIR /app

# Create user for running the application (security best practice)
RUN useradd -m -u 1001 appuser && \
    chown -R appuser:appuser /app /tmp

# Copy the reporter script
COPY powervs_reporter.py /app/
RUN chmod +x /app/powervs_reporter.py && \
    chown appuser:appuser /app/powervs_reporter.py

# Switch to appuser and install plugins in user context
USER appuser
RUN ibmcloud plugin install power-iaas -f
RUN ibmcloud plugin install cloud-object-storage -f

# Set environment variables
ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

# Default command
CMD ["python3", "/app/powervs_reporter.py"]