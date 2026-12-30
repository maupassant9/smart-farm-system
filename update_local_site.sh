sudo cp -a templates/. /opt/smart-farm/templates/ && 
sudo cp app.py /opt/smart-farm/app.py && 
sudo cp farm_map_extension.py /opt/smart-farm/farm_map_extension.py &&
sudo cp farm_map_view_extension.py /opt/smart-farm/farm_map_view_extension.py &&
sudo cp -a static/. /opt/smart-farm/static/ && 
sudo cp requirements.txt /opt/smart-farm/requirements.txt &&
sudo systemctl restart smart-farm
