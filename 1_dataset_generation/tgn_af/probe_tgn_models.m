function probe_tgn_models(outfile)
% PROBE_TGN_MODELS  Record the exact wlanTGnChannel geometry of TGn Model-A ... Model-F.
%   probe_tgn_models(OUTFILE) writes the JSON that tgn_profiles.py reads. The probe
%   recorded for the paper is shipped as _probe_tgn_models.json; by default a new
%   file _probe_tgn_models_regenerated.json is written next to this script so that the
%   shipped one is never overwritten. Run from a shell:
%     matlab -batch "addpath('1_dataset_generation/tgn_af'); probe_tgn_models"
if nargin < 1 || isempty(outfile)
  outfile = fullfile(fileparts(mfilename('fullpath')), '_probe_tgn_models_regenerated.json');
end
models = {'Model-A','Model-B','Model-C','Model-D','Model-E','Model-F'};
out = struct('schema_version',1,'source','MATLAB wlanTGnChannel info()','models',struct([]));
for i=1:numel(models)
  ch = wlanTGnChannel('SampleRate',20e6,'DelayProfile',models{i}, ...
      'NumTransmitAntennas',1,'NumReceiveAntennas',1, ...
      'TransmitReceiveDistance',10,'EnvironmentalSpeed',0, ...
      'CarrierFrequency',5.25e9,'NormalizePathGains',true, ...
      'NormalizeChannelOutputs',false,'LargeScaleFadingEffect','None', ...
      'RandomStream','mt19937ar with seed','ChannelFiltering',false, ...
      'NumSamples',1,'OutputDataType','double','Seed',1);
  m = info(ch);
  d = m.PathDelays(:);
  g = m.AveragePathGains(:);
  p = 10.^(g/10); p = p/sum(p);
  rms = sqrt(sum(p.*(d - sum(p.*d)).^2));
  r = struct('matlab_profile',models{i},'letter',models{i}(end), ...
      'path_count',numel(d),'filter_shape',size(m.ChannelFilterCoefficients), ...
      'filter_delay',m.ChannelFilterDelay, ...
      'path_delays_seconds',d.','average_path_gains_db',g.', ...
      'rms_delay_spread_seconds',rms,'max_delay_seconds',max(d), ...
      'matlab_version',version,'wlan_version',ver('wlan'));
  if isempty(out.models); out.models = r; else; out.models(end+1) = r; end
  release(ch);
end
fid = fopen(outfile,'w');
assert(fid > 0, 'cannot open %s for writing', outfile);
fprintf(fid,'%s\n',jsonencode(out,'PrettyPrint',true));
fclose(fid);
fprintf('WROTE_PROBE %s\n', outfile);
end
